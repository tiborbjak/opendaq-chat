#pragma once
#include "common.h"

#include <coretypes/coretypes.h>
#include <coretypes/json_serializer_factory.h>

#include <functional>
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
        Hears,
        Reaction
    };

    Kind kind{Kind::Unknown};
    double time{0};
    // The emoji of a reaction.
    std::string text;
    // The peers that the sender receives messages from.
    std::vector<std::string> serials;
    // The author of the message that a reaction is for, which `time` belongs to as well.
    std::string author;
    bool isRemoval{false};
};

static constexpr SizeT MaxMessageSize = 64 * 1024;

/*!
 * @brief Returns the text on one line, without invalid UTF-8 and characters that could control a terminal.
 */
std::string clean(const std::string& text, SizeT maxLength = MaxMessageSize);
std::string cleanName(const std::string& name);

/*!
 * @brief Returns the text with at most this many characters, the last of which is then an ellipsis.
 */
std::string shorten(const std::string& text, SizeT maxLength);

/*!
 * @brief Returns whether the text is exactly one emoji that the app knows.
 */
bool isEmoji(const std::string& text);

/*!
 * @brief Returns the emoji for use before a space.
 */
std::string padEmoji(const std::string& emoji);

bool isSerial(const std::string& serial);

/*!
 * @brief Returns whether a message can have this author's serial number and time.
 */
bool isPlausible(const std::string& serial, double time);

/*!
 * @brief Returns the time to the microsecond, as the app has it.
 *
 * The author and the time identify a message, so the result must be the same number everywhere.
 */
double roundTime(double time);

/*!
 * @brief Calls the function with the JSON object.
 * @throws DaqException when the data isn't an object or is nested too deeply.
 */
void readJson(const std::string& data, const std::function<void(const SerializedObjectPtr&)>& read);
double readTime(const SerializedObjectPtr& fields);

/*!
 * @brief Returns the message in the JSON object, which is of an unknown kind when it is malformed.
 */
Message decode(const std::string& data);

// Types of this module have an overload of their own.
template <typename Value>
void writeValue(const SerializerPtr& json, const Value& value)
{
    if constexpr (std::is_same_v<Value, bool>)
        json.writeBool(value);
    else if constexpr (std::is_floating_point_v<Value>)
        json.writeFloat(value);
    else if constexpr (std::is_integral_v<Value>)
        json.writeInt(value);
    else if constexpr (std::is_convertible_v<const Value&, std::string>)
        json.writeString(std::string(value));
    else
    {
        json.startList();
        for (const auto& item : value)
            writeValue(json, item);
        json.endList();
    }
}

template <typename Value, typename... Rest>
void writeFields(const SerializerPtr& json, const char* key, const Value& value, const Rest&... rest)
{
    json.key(key);
    writeValue(json, value);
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
