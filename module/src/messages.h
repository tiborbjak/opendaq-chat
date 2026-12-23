#pragma once
#include "common.h"

#include <coretypes/coretypes.h>
#include <coretypes/json_serializer_factory.h>

#include <string>
#include <type_traits>
#include <vector>

BEGIN_NAMESPACE_CHAT_MODULE

struct Message
{
    // A peer can send messages of a kind that this version doesn't know.
    enum class Kind
    {
        Unknown,
        Text,
        Hears
    };

    Kind kind{Kind::Unknown};
    double time{0};
    std::string text;
    // The peers that the sender receives messages from.
    std::vector<std::string> serials;
};

static constexpr SizeT MaxMessageSize = 64 * 1024;

/*!
 * @brief Returns the text on one line, without invalid UTF-8 and characters that could control a terminal.
 */
std::string clean(const std::string& text, SizeT maxLength = MaxMessageSize);
std::string cleanName(const std::string& name);

/*!
 * @brief Returns the message in the JSON object, which is of an unknown kind when it is malformed.
 */
Message decode(const std::string& data);

template <typename Value, typename... Rest>
void writeFields(const SerializerPtr& json, const char* key, const Value& value, const Rest&... rest)
{
    json.key(key);
    if constexpr (std::is_same_v<Value, bool>)
        json.writeBool(value);
    else if constexpr (std::is_floating_point_v<Value>)
        json.writeFloat(value);
    else if constexpr (std::is_integral_v<Value>)
        json.writeInt(value);
    else if constexpr (std::is_same_v<Value, std::vector<std::string>>)
    {
        json.startList();
        for (const auto& item : value)
            json.writeString(item);
        json.endList();
    }
    else
        json.writeString(std::string(value));

    if constexpr (sizeof...(rest) > 0)
        writeFields(json, rest...);
}

/*!
 * @brief Returns a JSON object with fields given as pairs of a key and a value.
 */
template <typename... Fields>
std::string encode(const Fields&... fields)
{
    const auto json = JsonSerializer();
    json.startObject();
    writeFields(json, fields...);
    json.endObject();
    return json.getOutput();
}

END_NAMESPACE_CHAT_MODULE
