#include "history.h"

#include <algorithm>
#include <iterator>

BEGIN_NAMESPACE_CHAT_MODULE

static constexpr SizeT MaxEntries = 200;
static constexpr SizeT MaxSize = 256 * 1024;
static constexpr SizeT MaxShown = 20;
static constexpr SizeT MaxEmoji = 20;
static constexpr SizeT MaxReactors = 50;

void writeValue(const SerializerPtr& json, const Entry& entry)
{
    json.startObject();
    writeFields(json, "serial", entry.serial, "name", entry.name, "time", entry.time, "text", entry.text);
    json.key("reactions");
    json.startObject();
    for (const auto& [emoji, serials] : entry.reactions)
        writeFields(json, emoji.c_str(), serials.size());
    json.endObject();
    json.endObject();
}

void writeValue(const SerializerPtr& json, const std::optional<Entry>& entry)
{
    if (entry)
        return writeValue(json, *entry);
    json.startObject();
    json.endObject();
}

static std::string encodeForPeers(const Entry& entry, bool withReactions)
{
    const auto json = JsonSerializer();
    json.startObject();
    writeFields(json, "serial", entry.serial, "name", entry.name, "time", entry.time, "text", entry.text);
    if (withReactions)
    {
        json.key("reactions");
        json.startObject();
        for (const auto& [emoji, serials] : entry.reactions)
            writeFields(json, emoji.c_str(), serials);
        json.endObject();
    }
    json.endObject();
    return json.getOutput();
}

static auto findEmoji(Reactions& reactions, const std::string& emoji)
{
    return std::find_if(reactions.begin(), reactions.end(), [&emoji](const auto& reaction) { return reaction.first == emoji; });
}

// Returns false if the reaction is there already or would exceed a limit.
static bool addReaction(Reactions& reactions, const std::string& emoji, const std::string& serial)
{
    const auto known = findEmoji(reactions, emoji);
    if (known == reactions.end())
    {
        if (reactions.size() >= MaxEmoji)
            return false;
        reactions.push_back({emoji, {serial}});
        return true;
    }
    auto& serials = known->second;
    if (serials.size() >= MaxReactors || std::count(serials.begin(), serials.end(), serial) > 0)
        return false;
    serials.push_back(serial);
    return true;
}

static bool removeReaction(Reactions& reactions, const std::string& emoji, const std::string& serial)
{
    const auto known = findEmoji(reactions, emoji);
    if (known == reactions.end())
        return false;
    auto& serials = known->second;
    const auto found = std::find(serials.begin(), serials.end(), serial);
    if (found == serials.end())
        return false;
    serials.erase(found);
    if (serials.empty())
        reactions.erase(known);
    return true;
}

static bool canKeep(const Entry& entry)
{
    return isPlausible(entry.serial, entry.time) && entry.text.size() <= MaxMessageSize;
}

static auto findSame(std::vector<Entry>& entries, const Entry& entry)
{
    const auto isSame = [&entry](const Entry& other)
    { return other.time == entry.time && other.serial == entry.serial && other.text == entry.text; };
    return std::find_if(entries.begin(), entries.end(), isSame);
}

// Moves on to the next item, whatever this one is.
static void skip(const SerializedListPtr& list)
{
    if (list.getCurrentItemType() == ctList)
        list.readSerializedList();
    else if (list.getCurrentItemType() == ctObject)
        list.readSerializedObject();
    else
        list.readObject(nullptr);
}

// Leaves out what isn't valid.
static Reactions readReactions(const SerializedObjectPtr& fields)
{
    Reactions reactions;
    try
    {
        const auto byEmoji = fields.readSerializedObject("reactions");
        for (const std::string emoji : byEmoji.getKeys())
        {
            if (!isEmoji(emoji) || byEmoji.getType(emoji) != ctList)
                continue;
            const auto serials = byEmoji.readSerializedList(emoji);
            for (SizeT i = 0, count = serials.getCount(); i < count; i++)
            {
                if (serials.getCurrentItemType() != ctString)
                {
                    skip(serials);
                    continue;
                }
                const auto serial = serials.readString().toStdString();
                if (isSerial(serial))
                    addReaction(reactions, emoji, serial);
            }
        }
    }
    catch (const DaqException&)
    {
        // It has none.
    }
    return reactions;
}

static Entry readEntry(const SerializedObjectPtr& fields)
{
    Entry entry;
    entry.serial = fields.readString("serial").toStdString();
    entry.name = cleanName(fields.readString("name"));
    entry.time = readTime(fields);
    // One that is too long must still be so afterwards.
    entry.text = clean(fields.readString("text"), MaxMessageSize + 1);
    entry.reactions = readReactions(fields);
    return entry;
}

static std::vector<Entry> parse(const std::string& data)
{
    if (data.size() > MaxSize)
        DAQ_THROW_EXCEPTION(InvalidParameterException, "The history is too long");

    std::vector<Entry> entries;
    const auto read = [&entries](const SerializedObjectPtr& fields)
    {
        const auto items = fields.readSerializedList("history");
        const SizeT count = items.getCount();
        for (SizeT i = 0; i < count; i++)
        {
            SerializedObjectPtr item;
            if (items.getCurrentItemType() == ctObject)
                item = SerializedObjectPtr(items.readSerializedObject().detach());
            else
                skip(items);
            if (!item.assigned() || i + MaxEntries < count)
                continue;
            try
            {
                const auto entry = readEntry(item);
                if (!canKeep(entry))
                    continue;
                const auto same = findSame(entries, entry);
                if (same == entries.end())
                    entries.push_back(entry);
                else
                    *same = entry;
            }
            catch (const DaqException&)
            {
            }
        }
    };
    // The parser only takes an object.
    readJson("{\"history\":" + data + "}", read);
    return entries;
}

bool History::add(Entry& entry)
{
    if (!canKeep(entry))
        return true;

    std::scoped_lock lock(mutex);
    const auto known = findSame(entries, entry);
    if (known == entries.end())
    {
        insert(entry);
        return true;
    }
    // Whoever returned it can have given it another name.
    known->isShown = known->isShown && known->name == entry.name;
    known->name = entry.name;
    entry.reactions = known->reactions;
    return !known->isShown;
}

std::vector<Entry> History::merge(const std::string& data)
{
    const auto fetched = parse(data);

    std::scoped_lock lock(mutex);
    std::vector<Entry> added;
    for (const auto& entry : fetched)
    {
        const auto known = findSame(entries, entry);
        if (known == entries.end())
        {
            insert(entry);
            added.push_back(entry);
            continue;
        }
        for (const auto& [emoji, serials] : entry.reactions)
        {
            for (const auto& serial : serials)
                addReaction(known->reactions, emoji, serial);
        }
    }

    std::vector<Entry> shown;
    for (auto entry = entries.rbegin(); entry != entries.rend() && shown.size() < MaxShown; ++entry)
    {
        if (findSame(added, *entry) == added.end())
            continue;
        entry->isShown = true;
        shown.push_back(*entry);
    }
    std::reverse(shown.begin(), shown.end());
    return shown;
}

bool History::react(const std::string& serial, const Message& reaction)
{
    std::scoped_lock lock(mutex);
    const auto entry = findMessage(reaction.author, reaction.time);
    if (entry == entries.end())
        return false;
    return (reaction.isRemoval ? removeReaction : addReaction)(entry->reactions, reaction.text, serial);
}

bool History::hasReacted(const std::string& serial, const Message& reaction)
{
    std::scoped_lock lock(mutex);
    const auto entry = findMessage(reaction.author, reaction.time);
    if (entry == entries.end())
        return false;
    const auto known = findEmoji(entry->reactions, reaction.text);
    return known != entry->reactions.end() && std::count(known->second.begin(), known->second.end(), serial) > 0;
}

std::optional<Entry> History::find(const std::string& author, double time)
{
    std::scoped_lock lock(mutex);
    const auto entry = findMessage(author, time);
    return entry == entries.end() ? std::nullopt : std::optional(*entry);
}

std::vector<Entry>::iterator History::findMessage(const std::string& author, double time)
{
    const auto isIt = [&](const Entry& entry) { return entry.time == time && entry.serial == author; };
    return std::find_if(entries.begin(), entries.end(), isIt);
}

void History::insert(Entry entry)
{
    const auto isBefore = [](double time, const Entry& other) { return time < other.time; };
    entries.insert(std::upper_bound(entries.begin(), entries.end(), entry.time, isBefore), std::move(entry));
    if (entries.size() > MaxEntries)
        entries.erase(entries.begin());
}

std::string History::last(Int count)
{
    const auto json = JsonSerializer();
    std::scoped_lock lock(mutex);
    const auto size = static_cast<Int>(entries.size());
    writeValue(json, std::vector<Entry>(entries.end() - std::clamp<Int>(count, 0, size), entries.end()));
    return json.getOutput();
}

std::string History::dump()
{
    // The newest comes first.
    std::vector<std::string> items;
    SizeT size = 2;
    std::scoped_lock lock(mutex);
    for (auto entry = entries.rbegin(); entry != entries.rend(); ++entry)
    {
        items.push_back(encodeForPeers(*entry, false));
        size += items.back().size() + 1;
        if (size > MaxSize)
        {
            items.pop_back();
            break;
        }
    }
    auto entry = entries.rbegin();
    for (SizeT i = 0; i < items.size(); i++, ++entry)
    {
        const auto item = encodeForPeers(*entry, true);
        const auto added = item.size() - items[i].size();
        if (entry->reactions.empty() || size + added > MaxSize)
            continue;
        items[i] = item;
        size += added;
    }

    std::string data;
    for (auto item = items.rbegin(); item != items.rend(); ++item)
        data += (data.empty() ? "" : ",") + *item;
    return "[" + data + "]";
}

END_NAMESPACE_CHAT_MODULE
