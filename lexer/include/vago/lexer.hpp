#pragma once

#include <cstddef>
#include <cstdint>
#include <map.hpp>
#include <stdexcept>
#include <string>
#include <lexer.hpp>

namespace vago {

class LexicalError : public std::runtime_error {
    public:
        LexicalError(
            std::size_t position,
            std::string lexeme,
            std::string detail
        );

        std::size_t position() const noexcept;
        const std::string& lexeme() const noexcept;
        const std::string& detail() const noexcept;

    private:
        std::size_t position_;
        std::string lexeme_;
        std::string detail_;
};

std::string strip_utf8_bom(const std::string& input);

std::uint64_t parse_num_lexeme(const std::string& lexeme);

class VagoLexer {
    public:
        VagoLexer();

        Designar::DynArray<Designar::Token> tokenize(
            const std::string& input
        ) const;

    private:
        Designar::Lexer lexer_;
        Designar::HashMap<std::string, std::string> keywords_;
};

Designar::DynArray<Designar::Token> tokenize(
    const std::string& input
);

} // namespace vago
