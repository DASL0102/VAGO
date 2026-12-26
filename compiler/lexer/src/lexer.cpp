#include <vago/lexer.hpp>

#include <cctype>
#include <limits>
#include <sstream>
#include <stdexcept>
#include <string>
#include <utility>

namespace vago {

    namespace {

        std::string format_lexical_error(
            std::size_t position,
            const std::string& lexeme,
            const std::string& detail
        ) {
            std::string msg = "Lexical error at position " + std::to_string(position);
            if (!lexeme.empty()) {
                msg += " (" + lexeme + ")";
            }
            msg += ": " + detail;
            return msg;
        }

        std::size_t extract_position_from_message(const std::string& message) {
            const std::string key = "position ";
            const std::size_t idx = message.find(key);
            if (idx == std::string::npos) {
                return 0;
            }
            std::size_t pos_idx = idx + key.size();
            std::size_t value = 0;
            bool has_digits = false;
            while (pos_idx < message.size() &&
                   std::isdigit(static_cast<unsigned char>(message[pos_idx]))) {
                has_digits = true;
                const std::size_t digit = static_cast<std::size_t>(message[pos_idx] - '0');
                value = value * 10 + digit;
                ++pos_idx;
            }
            return has_digits ? value : 0;
        }

        std::string extract_lexeme_snippet(const std::string& input, std::size_t pos) {
            if (pos >= input.size()) {
                return "";
            }
            std::ostringstream out;
            const std::size_t max_len = 24;
            std::size_t count = 0;
            for (std::size_t i = pos; i < input.size() && count < max_len; ++i, ++count) {
                const unsigned char ch = static_cast<unsigned char>(input[i]);
                if (ch == ' ' || ch == '\t' || ch == '\r' || ch == '\n') {
                    if (count > 0) {
                        break;
                    }
                    continue;
                }
                if (ch >= 0x20 && ch <= 0x7E) {
                    out << static_cast<char>(ch);
                } else {
                    static const char hex[] = "0123456789ABCDEF";
                    out << "\\x" << hex[(ch >> 4) & 0x0F] << hex[ch & 0x0F];
                }
            }
            return out.str();
        }

    } // namespace

    LexicalError::LexicalError(
        std::size_t position,
        std::string lexeme,
        std::string detail
    )
        : std::runtime_error(format_lexical_error(position, lexeme, detail)),
          position_(position),
          lexeme_(std::move(lexeme)),
          detail_(std::move(detail)) {}

    std::size_t LexicalError::position() const noexcept {
        return position_;
    }

    const std::string& LexicalError::lexeme() const noexcept {
        return lexeme_;
    }

    const std::string& LexicalError::detail() const noexcept {
        return detail_;
    }

    std::string strip_utf8_bom(const std::string& input) {
        if (input.size() >= 3 &&
            static_cast<unsigned char>(input[0]) == 0xEF &&
            static_cast<unsigned char>(input[1]) == 0xBB &&
            static_cast<unsigned char>(input[2]) == 0xBF) {
            return input.substr(3);
        }
        return input;
    }

    std::uint64_t parse_num_lexeme(const std::string& lexeme) {
        const std::string prefix = "[NUM_";
        if (lexeme.size() < prefix.size() + 2 ||
            lexeme.compare(0, prefix.size(), prefix) != 0 ||
            lexeme.back() != ']') {
            throw std::invalid_argument("Invalid TK_NUM lexeme format: " + lexeme);
        }

        std::uint64_t value = 0;
        const std::size_t digits_end = lexeme.size() - 1;
        for (std::size_t i = prefix.size(); i < digits_end; ++i) {
            const unsigned char ch = static_cast<unsigned char>(lexeme[i]);
            if (ch < '0' || ch > '9') {
                throw std::invalid_argument("Non-digit character in TK_NUM lexeme: " + lexeme);
            }
            const std::uint64_t digit = static_cast<std::uint64_t>(ch - '0');
            if (value > (std::numeric_limits<std::uint64_t>::max() - digit) / 10) {
                throw std::out_of_range("TK_NUM value exceeds 64-bit unsigned range: " + lexeme);
            }
            value = value * 10 + digit;
        }
        return value;
    }

    VagoLexer::VagoLexer() {
        const std::string digits = "(0|1|2|3|4|5|6|7|8|9)";
        const std::string letters =
            "(A|B|C|D|E|F|G|H|I|J|K|L|M|N|O|P|Q|R|S|T|U|V|W|X|Y|Z)";
        const std::string symbol_char = "(" + letters + "|" + digits + "|_)";

        lexer_.add_token("TK_NUM", "\\[NUM_" + digits + "+\\]");
        lexer_.add_token("TK_DELIM", "\\[DELIM_END\\]");
        lexer_.add_token("TK_OP_ASSIGN", "\\[OP_ASSIGN\\]");
        lexer_.add_token("TK_PAREN_OPEN", "\\[C_SHAPE_LEFT\\]");
        lexer_.add_token("TK_PAREN_CLOSE", "\\[C_SHAPE_RIGHT\\]");
        lexer_.add_token("TK_COMMA", "\\[SIDE_SWIPE\\]");
        lexer_.add_token("TK_OP_MATH", "\\[OP_MATH_(ADD|SUB)\\]");
        lexer_.add_token("TK_OP_REL", "\\[OP_REL_(EQ|NEQ)\\]");
        lexer_.add_token("TK_OP_LESS_EQ", "\\[POINT_LEFT_EQ\\]");
        lexer_.add_token("TK_OP_GREATER_EQ", "\\[POINT_RIGHT_EQ\\]");
        lexer_.add_token("TK_OP_LESS", "\\[POINT_LEFT\\]");
        lexer_.add_token("TK_OP_GREATER", "\\[POINT_RIGHT\\]");
        lexer_.add_token("TK_OP_AND", "\\[OP_LOGIC_AND\\]");
        lexer_.add_token("TK_OP_OR", "\\[OP_LOGIC_OR\\]");
        lexer_.add_token("TK_BLOCK_START", "\\[BLOCK_START\\]");
        lexer_.add_token("TK_BLOCK_END", "\\[BLOCK_END\\]");
        lexer_.add_token("TK_CHAR", "\\[FINGER_SPELL_" + letters + "\\]");
        lexer_.add_token("TK_EOF", "\\[(EOF|REST_STATE_FINAL)\\]");

        // A string is one or more finger-spelled letters between QUOTE gestures.
        const std::string finger_spell = "\\[FINGER_SPELL_" + letters + "\\]";
        const std::string string_separator = "( |\t|\r|\n|\\[REST_STATE\\])*";
        lexer_.add_token(
            "TK_STRING",
            "\\[QUOTE\\]" + string_separator +
            "(" + finger_spell + string_separator + ")+\\[QUOTE\\]"
        );
        lexer_.add_token("TK_QUOTE", "\\[QUOTE\\]");

        // Comment boundaries are internal tokens (not returned to the parser).
        lexer_.add_token("TK_COMMENT_START", "\\[CROSS_ARMS\\]");
        lexer_.add_token("TK_COMMENT_END", "\\[UNCROSS\\]");
        lexer_.add_token("TK_SPACE", "\\[REST_STATE\\]");
        lexer_.add_token("TK_SPACE", "( |\t|\r|\n)+");
        lexer_.add_token("TK_SYMBOL", "\\[" + symbol_char + "+\\]");

        // Symbol table reclassified using a hashmap
        keywords_.insert("[LOOP_CIRCULAR]", "TK_KW_WHILE");
        keywords_.insert("[ARMS_CROSSED_IF]", "TK_KW_IF");
        keywords_.insert("[PALM_FLIP]", "TK_KW_ELSE");
        keywords_.insert("[INDEX_EXTENDED]", "TK_KW_POINT");
        keywords_.insert("[FRAME_SHAPE]", "TK_KW_GROUP");
        keywords_.insert("[ZIG_ZAG_MOTION]", "TK_KW_LINE");
        keywords_.insert("[DOT_CIRCLE]", "TK_KW_CIRCLE");
        keywords_.insert("[PALM_UP]", "TK_KW_POS");
        keywords_.insert("[PALM_DOWN]", "TK_KW_NEG");
        keywords_.insert("[ID_QUAD_1]", "TK_ID");
        keywords_.insert("[ID_QUAD_2]", "TK_ID");
        keywords_.insert("[ID_QUAD_3]", "TK_ID");
        keywords_.insert("[ID_QUAD_4]", "TK_ID");
        keywords_.insert("[ID_QUAD_5]", "TK_ID");
        keywords_.insert("[ID_QUAD_6]", "TK_ID");
    }

    Designar::DynArray<Designar::Token> VagoLexer::tokenize(
        const std::string& input
    ) const {
        Designar::DynArray<Designar::Token> scanned;
        try {
            scanned = lexer_.tokenize(input);
        } catch (const std::exception& error) {
            const std::string raw_msg = error.what();
            const std::size_t pos = extract_position_from_message(raw_msg);
            const std::string snippet = extract_lexeme_snippet(input, pos);
            throw LexicalError(pos, snippet, raw_msg);
        }

        Designar::DynArray<Designar::Token> result;
        bool in_comment = false;
        std::size_t comment_start = 0;

        for (std::size_t i = 0; i < scanned.size(); ++i) {
            Designar::Token token = scanned[i];

            if (token.name == "TK_COMMENT_START") {
                if (in_comment) {
                    throw LexicalError(
                        token.position,
                        token.lexeme,
                        "Nested VAGO comment"
                    );
                }
                in_comment = true;
                comment_start = token.position;
                continue;
            }

            if (token.name == "TK_COMMENT_END") {
                if (!in_comment) {
                    throw LexicalError(
                        token.position,
                        token.lexeme,
                        "Unexpected [UNCROSS]"
                    );
                }
                in_comment = false;
                continue;
            }

            if (in_comment) continue;

            if (token.name == "TK_QUOTE") {
                throw LexicalError(
                    token.position,
                    token.lexeme,
                    "Malformed or unterminated VAGO string"
                );
            }
            if (token.name == "TK_SPACE") continue;

            if (token.name == "TK_SYMBOL") {
                const std::string* name = keywords_.search(token.lexeme);
                if (name == nullptr) {
                    throw LexicalError(
                        token.position,
                        token.lexeme,
                        "Unknown VAGO gesture"
                    );
                }
                token.name = *name;
            }
            result.append(token);
        }

        if (in_comment) {
            throw LexicalError(
                comment_start,
                "[CROSS_ARMS]",
                "Unterminated VAGO comment"
            );
        }
        return result;
    }

    Designar::DynArray<Designar::Token> tokenize(const std::string& input) {

        static const VagoLexer shared_lexer;
        return shared_lexer.tokenize(input);
    }

} // namespace vago
