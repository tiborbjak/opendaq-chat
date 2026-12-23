#include "messages.h"
#include "emojis.h"

#include <coretypes/json_deserializer_factory.h>

#include <algorithm>
#include <chrono>
#include <cmath>
#include <iterator>

BEGIN_NAMESPACE_CHAT_MODULE

static constexpr SizeT MaxNameLength = 32;
static constexpr SizeT MaxSerialLength = 64;
static constexpr double MaxClockDifference = 24 * 60 * 60;
static constexpr int MaxNesting = 8;
static constexpr double MaxTime = 253402300800;  // the end of the year 9999
static constexpr char32_t Invalid = 0xFFFD;

// Moves on by one byte when it isn't valid UTF-8.
static char32_t readCharacter(const std::string& text, SizeT& pos)
{
    const auto first = static_cast<unsigned char>(text[pos++]);
    if (first < 0x80)
        return first;

    const SizeT more = first >= 0xF0 ? 3 : first >= 0xE0 ? 2 : 1;
    if (first < 0xC2 || first > 0xF4 || pos + more > text.size())
        return Invalid;

    char32_t character = first & (0x3F >> more);
    for (SizeT i = pos; i < pos + more; i++)
    {
        if ((text[i] & 0xC0) != 0x80)
            return Invalid;
        character = (character << 6) | (text[i] & 0x3F);
    }
    const bool isTooLong = character < (more == 3 ? 0x10000u : more == 2 ? 0x800u : 0x80u);
    if (isTooLong || character > 0x10FFFF || (character >= 0xD800 && character < 0xE000))
        return Invalid;

    pos += more;
    return character;
}

// Control characters, line separators and those that reorder the text around them.
static bool isUnsafe(char32_t c)
{
    return c < 0x20 || (c >= 0x7F && c < 0xA0) || c == 0x061C || c == 0x200E || c == 0x200F || (c >= 0x2028 && c <= 0x202E) ||
           (c >= 0x2066 && c <= 0x2069);
}

std::string clean(const std::string& text, SizeT maxLength)
{
    std::string cleaned;
    bool wasBreak = false;
    for (SizeT pos = 0, length = 0; pos < text.size() && length < maxLength;)
    {
        const auto start = pos;
        const auto c = readCharacter(text, pos);
        const bool isBreak = c == '\t' || c == '\r' || c == '\n';
        if (!isBreak || !wasBreak)
        {
            cleaned += isBreak ? " " : (c == Invalid || isUnsafe(c)) ? "\xEF\xBF\xBD" : text.substr(start, pos - start);
            length++;
        }
        wasBreak = isBreak;
    }
    cleaned.erase(cleaned.find_last_not_of(' ') + 1);
    return cleaned.erase(0, cleaned.find_first_not_of(' '));
}

std::string cleanName(const std::string& name)
{
    const auto cleaned = clean(name, MaxNameLength);
    return cleaned.empty() ? "anonymous" : cleaned;
}

std::string shorten(const std::string& text, SizeT maxLength)
{
    SizeT end = 0;
    for (SizeT pos = 0, length = 0; pos < text.size(); length++)
    {
        if (length + 1 == maxLength)
            end = pos;
        if (length == maxLength)
            return text.substr(0, end) + "\xE2\x80\xA6";
        readCharacter(text, pos);
    }
    return text;
}

bool isEmoji(const std::string& text)
{
    if (text.empty() || text.find(' ') != std::string::npos)
        return false;
    // The character after the space, so the row that starts with the emoji comes before it.
    const auto next = std::upper_bound(std::begin(EmojiRows), std::end(EmojiRows), " " + text + "!");
    return next != std::begin(EmojiRows) && std::prev(next)->find(" " + text + " ") != std::string_view::npos;
}

std::string padEmoji(const std::string& emoji)
{
    return NarrowEmoji.find(" " + emoji + " ") == std::string_view::npos ? emoji : emoji + " ";
}

bool isSerial(const std::string& serial)
{
    return !serial.empty() && clean(serial, MaxSerialLength) == serial;
}

bool isPlausible(const std::string& serial, double time)
{
    // A time far in the future would keep a message at the end of the history.
    const std::chrono::duration<double> now = std::chrono::system_clock::now().time_since_epoch();
    return isSerial(serial) && time >= 0 && time <= now.count() + MaxClockDifference;
}

double roundTime(double time)
{
    double seconds = 0;
    const double microseconds = std::nearbyint(std::modf(time, &seconds) * 1e6);
    return seconds + microseconds / 1e6;
}

// The JSON parser is recursive, so deep nesting would overflow the stack.
static bool isNestedTooDeeply(const std::string& data)
{
    int depth = 0;
    bool inString = false;
    for (SizeT i = 0; i < data.size() && depth <= MaxNesting; i++)
    {
        const char c = data[i];
        if (inString && c == '\\')
            i++;
        else if (c == '"')
            inString = !inString;
        else if (!inString)
            depth += (c == '[' || c == '{') - (c == ']' || c == '}');
    }
    return depth > MaxNesting;
}

void readJson(const std::string& data, const std::function<void(const SerializedObjectPtr&)>& read)
{
    if (isNestedTooDeeply(data))
        DAQ_THROW_EXCEPTION(InvalidParameterException, "The JSON is nested too deeply");
    JsonDeserializer().callCustomProc(Procedure([&read](const SerializedObjectPtr& fields) { read(fields); }), String(data));
}

double readTime(const SerializedObjectPtr& fields)
{
    return roundTime(fields.getType("time") == ctInt ? static_cast<double>(fields.readInt("time")) : fields.readFloat("time"));
}

static Message readMessage(const SerializedObjectPtr& fields)
{
    Message message;
    if (fields.hasKey("hears"))
    {
        const auto serials = fields.readSerializedList("hears");
        for (SizeT i = 0; i < serials.getCount(); i++)
            message.serials.push_back(serials.readString());
        message.kind = Message::Kind::Hears;
    }
    else if (fields.hasKey("reaction") || fields.hasKey("took_back"))
    {
        message.isRemoval = !fields.hasKey("reaction");
        message.text = fields.readString(message.isRemoval ? "took_back" : "reaction").toStdString();
        message.author = fields.readString("serial").toStdString();
        message.time = readTime(fields);
        if (isEmoji(message.text) && isPlausible(message.author, message.time))
            message.kind = Message::Kind::Reaction;
    }
    else if (fields.hasKey("text"))
    {
        message.text = clean(fields.readString("text"));
        message.time = readTime(fields);
        if (message.time >= 0 && message.time < MaxTime)
            message.kind = Message::Kind::Text;
    }
    return message;
}

Message decode(const std::string& data)
{
    Message message;
    if (data.size() > MaxMessageSize)
        return message;

    try
    {
        readJson(data, [&message](const SerializedObjectPtr& fields) { message = readMessage(fields); });
    }
    catch (const DaqException&)
    {
    }
    return message;
}

END_NAMESPACE_CHAT_MODULE
