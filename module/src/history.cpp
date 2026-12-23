#include "history.h"

#include <algorithm>

BEGIN_NAMESPACE_CHAT_MODULE

static constexpr SizeT MaxEntries = 200;
static constexpr SizeT MaxSize = 256 * 1024;
static constexpr SizeT MaxShown = 20;

void writeValue(const SerializerPtr& json, const Entry& entry)
{
    json.startObject();
    writeFields(json, "serial", entry.serial, "name", entry.name, "time", entry.time, "text", entry.text);
    json.key("reactions");
    json.startObject();
    json.endObject();
    json.endObject();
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

static Entry readEntry(const SerializedObjectPtr& fields)
{
    Entry entry;
    entry.serial = fields.readString("serial").toStdString();
    entry.name = cleanName(fields.readString("name"));
    entry.time = readTime(fields);
    // One that is too long must still be so afterwards.
    entry.text = clean(fields.readString("text"), MaxMessageSize + 1);
    return entry;
}

// Moves on to the next item, whatever this one is.
static void skip(const SerializedListPtr& list)
{
    if (list.getCurrentItemType() == ctList)
        list.readSerializedList();
    else
        list.readObject(nullptr);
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

bool History::add(const Entry& entry)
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
    return !known->isShown;
}

std::vector<Entry> History::merge(const std::string& data)
{
    auto fetched = parse(data);

    std::scoped_lock lock(mutex);
    const auto isKnown = [this](const Entry& entry) { return findSame(entries, entry) != entries.end(); };
    fetched.erase(std::remove_if(fetched.begin(), fetched.end(), isKnown), fetched.end());
    for (const auto& entry : fetched)
        insert(entry);

    std::vector<Entry> shown;
    for (auto entry = entries.rbegin(); entry != entries.rend() && shown.size() < MaxShown; ++entry)
    {
        if (findSame(fetched, *entry) == fetched.end())
            continue;
        entry->isShown = true;
        shown.push_back(*entry);
    }
    std::reverse(shown.begin(), shown.end());
    return shown;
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
    std::string items;
    std::scoped_lock lock(mutex);
    for (auto entry = entries.rbegin(); entry != entries.rend(); ++entry)
    {
        const auto item = encode("serial", entry->serial, "name", entry->name, "time", entry->time, "text", entry->text);
        if (item.size() + items.size() + 3 > MaxSize)
            break;
        items = item + (items.empty() ? "" : ",") + items;
    }
    return "[" + items + "]";
}

END_NAMESPACE_CHAT_MODULE
