#include "chat.h"

#include <coreobjects/callable_info_factory.h>
#include <coreobjects/permission_mask_builder_factory.h>
#include <coreobjects/permissions_builder_factory.h>
#include <opendaq/custom_log.h>
#include <opendaq/data_descriptor_factory.h>
#include <opendaq/device_info_factory.h>
#include <opendaq/folder_config_ptr.h>
#include <opendaq/instance_factory.h>
#include <opendaq/logger_factory.h>
#include <opendaq/logger_sink_factory.h>
#include <opendaq/mirrored_signal_config_ptr.h>
#include <opendaq/packet_factory.h>
#include <opendaq/reader_factory.h>
#include <opendaq/signal_factory.h>

#include <fmt/chrono.h>

#include <algorithm>
#include <chrono>
#include <cstring>
#include <ctime>
#include <future>
#include <random>
#include <regex>
#include <utility>

#ifdef _WIN32
#include <windows.h>
#else
#include <dlfcn.h>
#endif

BEGIN_NAMESPACE_CHAT_MODULE

using namespace std::chrono_literals;

static constexpr auto ScanInterval = 1s;
static constexpr auto PollInterval = 50ms;
static constexpr auto SubscribeTimeout = 5s;
static constexpr auto LinesInterval = 200ms;
static constexpr Int MaxLines = 15;
static constexpr SizeT MaxLineLength = 200;
static constexpr SizeT MaxWaiting = 100;
static constexpr SizeT MaxWaitingEvents = 1000;
static constexpr SizeT WorkerCount = 2;
static constexpr const char* DefaultPort = "7420";
static constexpr const char* ServerType = "OpenDAQNativeStreaming";

// The device must not be in the room. The message is the result of connecting to it.
struct NotAPeer : std::runtime_error
{
    using std::runtime_error::runtime_error;
};

static std::string createSerial()
{
    std::random_device random;
    return fmt::format("{:08x}{:08x}{:08x}{:08x}", random(), random(), random(), random());
}

// Returns the folder of the openDAQ library that this object comes from. The modules are in it or below.
static std::string getLibraryFolder(const BaseObjectPtr& object)
{
    const void* virtualTable = *reinterpret_cast<const void* const*>(object.getObject());
#ifdef _WIN32
    HMODULE library = nullptr;
    char file[MAX_PATH] = "";
    constexpr DWORD flags = GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS | GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT;
    GetModuleHandleExA(flags, static_cast<LPCSTR>(virtualTable), &library);
    GetModuleFileNameA(library, file, MAX_PATH);
    const std::string path = file;
#else
    Dl_info info{};
    dladdr(virtualTable, &info);
    const std::string path = info.dli_fname;
#endif
    return path.substr(0, path.find_last_of("/\\"));
}

Chat::Chat(const ContextPtr& hostContext, const ChatConfig& config, EventHandler onEvent, LinesHandler onLines)
    : name(cleanName(config.name))
    , serial(createSerial())
    , manufacturer(config.manufacturer)
    , discovery(config.discovery)
    , onEvent(std::move(onEvent))
    , onLines(std::move(onLines))
    , loggerComponent(hostContext.getLogger().getOrAddComponent("Chat"))
{
    if (manufacturer.rfind(RoomPrefix, 0) != 0)
        DAQ_THROW_EXCEPTION(InvalidParameterException, "The manufacturer of peers must start with \"{}\"", RoomPrefix);

    auto logSinks = List<ILoggerSink>();
    if (!config.logFile.empty())
        logSinks.pushBack(BasicFileLoggerSink(config.logFile));
    // Each has a logger of its own, as an instance removes components from its logger when it is destroyed.
    const auto createBuilder = [&]
    {
        const auto builder = InstanceBuilder().setModulePath(getLibraryFolder(hostContext)).setLogger(LoggerWithSinks(logSinks));
        return builder.setGlobalLogLevel(LogLevel::Warn).setSchedulerWorkerNum(WorkerCount);
    };
    startServer(createBuilder(), config.ports);
    client = createBuilder().build();

    manageThread = std::thread(&Chat::managePeers, this);
    historyThread = std::thread(&Chat::fetchHistories, this);
    messageThread = std::thread(&Chat::exchangeMessages, this);
}

Chat::~Chat()
{
    close();
}

void Chat::close()
{
    {
        std::scoped_lock lock(mutex);
        if (closing.exchange(true))
            return;
    }
    changed.notify_all();
    for (auto* thread : {&manageThread, &historyThread, &messageThread})
    {
        if (thread->joinable())
            thread->join();
    }
    peers.clear();
    devicesToRemove.clear();
    peersToFetch.clear();
    client.release();
    outbox.release();
    server.release();
}

void Chat::startServer(const InstanceBuilderPtr& builder, const std::vector<Int>& ports)
{
    const auto info = DeviceInfo("", name);
    info.setManufacturer(manufacturer);
    info.setSerialNumber(serial);
    builder.setDefaultRootDeviceInfo(info);
    // A peer can't add two devices with the same local id.
    builder.setDefaultRootDeviceLocalId("opendaq-chat-" + serial);
    if (discovery)
        builder.addDiscoveryServer("mdns");
    server = builder.build();

    // The default root device ignores the name in its info.
    const auto rootDevice = server.getRootDevice();
    rootDevice.setName(name);

    const FolderConfigPtr signals = rootDevice.getItem("Sig");
    const auto descriptor = DataDescriptorBuilder().setSampleType(SampleType::UInt8).build();
    outbox = SignalWithDescriptor(server.getContext(), descriptor, signals, "outbox");
    signals.addItem(outbox);

    rootDevice.addProperty(FunctionProperty("History", FunctionInfo(ctString)));
    rootDevice.setPropertyValue("History", Function([history = history] { return String(history->dump()); }));

    // Otherwise peers can change this device, and even make it connect to others.
    const auto readOnly = PermissionMaskBuilder().read().execute();
    rootDevice.getPermissionManager().setPermissions(PermissionsBuilder().assign("everyone", readOnly).build());

    const auto config = server.getAvailableServerTypes().get(ServerType).createDefaultConfig();
    for (const auto candidate : ports)
    {
        config.setPropertyValue("NativeStreamingPort", candidate);
        try
        {
            const auto nativeServer = server.addServer(ServerType, config);
            port = candidate;
            if (discovery)
                nativeServer.enableDiscovery();
            return;
        }
        catch (const DaqException&)
        {
            if (candidate == ports.back())
                throw;
        }
    }
}

template <typename T>
bool Chat::enqueue(std::deque<T>& queue, const T& item)
{
    {
        std::scoped_lock lock(mutex);
        if (closing || queue.size() >= MaxWaiting)
            return false;
        queue.push_back(item);
    }
    changed.notify_all();
    return true;
}

bool Chat::send(const std::string& text)
{
    const auto now = std::chrono::duration_cast<std::chrono::microseconds>(std::chrono::system_clock::now().time_since_epoch());
    const Message message{Message::Kind::Text, static_cast<double>(now.count()) / 1e6, clean(text), {}};
    if (message.text.empty() || encode("text", message.text).size() > MaxMessageSize - 100)
        return false;
    return enqueue(messagesToSend, message);
}

bool Chat::connect(const std::string& address)
{
    static const std::regex pattern(R"((\[[0-9a-fA-F:.]+(%[\w.-]+)?\]|[\w.-]+)(:(\d{1,5}))?)");
    std::smatch match;
    if (address.size() > 300 || !std::regex_match(address, match, pattern))
        return false;

    const std::string portText = match[4].matched ? match[4].str() : DefaultPort;
    const int number = std::stoi(portText);
    return number > 0 && number < 65536 && enqueue(addresses, match[1].str() + ":" + portText);
}

bool Chat::react(const std::string& author, double time, const std::string& emoji)
{
    if (!isEmoji(emoji))
        return false;

    Message reaction;
    reaction.kind = Message::Kind::Reaction;
    reaction.time = roundTime(time);
    reaction.text = emoji;
    reaction.author = author;
    {
        std::scoped_lock lock(mutex);
        if (closing || messagesToSend.size() >= MaxWaiting)
            return false;
        reaction.isRemoval = history->hasReacted(serial, reaction);
        if (!history->react(serial, reaction))
            return false;
        messagesToSend.push_back(reaction);
    }
    changed.notify_all();
    return true;
}

std::string Chat::who()
{
    const auto json = JsonSerializer();
    const auto write = [&json](const std::string& serial, const std::string& name, bool me, bool hearsMe)
    {
        json.startObject();
        writeFields(json, "serial", serial, "name", name, "me", me, "hears_me", hearsMe, "connected", true);
        json.endObject();
    };

    json.startList();
    write(serial, name, true, true);
    {
        std::scoped_lock lock(mutex);
        for (const auto& [_, peer] : peers)
            write(peer->serial, peer->name, false, peer->hearsMe);
    }
    json.endList();
    return json.getOutput();
}

std::string Chat::getHistory(Int count)
{
    const auto json = JsonSerializer();
    writeValue(json, history->last(count));
    return json.getOutput();
}

void Chat::managePeers()
{
    while (!closing)
    {
        std::deque<std::string> newAddresses;
        std::deque<DevicePtr> devices;
        {
            std::unique_lock lock(mutex);
            changed.wait_for(lock, ScanInterval, [this] { return closing || !addresses.empty() || !devicesToRemove.empty(); });
            newAddresses.swap(addresses);
            devices.swap(devicesToRemove);
        }
        try
        {
            for (const auto& device : devices)
                client.removeDevice(device);
            for (auto address = newAddresses.begin(); address != newAddresses.end() && !closing; ++address)
                connectTo(*address);
            if (discovery)
                scan();
        }
        catch (const std::exception& e)
        {
            LOG_W("Could not manage the peers: {}", e.what());
        }
    }
}

void Chat::scan()
{
    for (const auto& info : client.getAvailableDevices())
    {
        if (closing)
            return;
        // Other devices on the network must be left alone.
        if (info.getManufacturer() != manufacturer)
            continue;

        const std::string peerSerial = info.getSerialNumber();
        if (peerSerial.empty() || peerSerial == serial || isKnown(peerSerial))
            continue;
        try
        {
            addPeer(info.getConnectionString());
        }
        catch (const std::exception& e)
        {
            LOG_D("Could not connect to a discovered peer: {}", clean(e.what()));
        }
    }
}

void Chat::connectTo(const std::string& address)
{
    std::string peerName;
    std::string result = "connected";
    try
    {
        peerName = addPeer("daq.nd://" + address);
    }
    catch (const NotAPeer& e)
    {
        result = e.what();
    }
    catch (const std::exception& e)
    {
        result = "failed";
        LOG_W("Could not connect to {}: {}", address, clean(e.what()));
    }
    addEvent(encode("event", "connection", "address", address, "name", peerName, "result", result));
}

std::string Chat::addPeer(const std::string& connectionString)
{
    DevicePtr device;
    try
    {
        device = client.addDevice(connectionString);
    }
    catch (const DaqException& e)
    {
        if (e.getErrCode() == OPENDAQ_ERR_DUPLICATEITEM || e.getErrCode() == OPENDAQ_ERR_ALREADYEXISTS)
            throw NotAPeer("already_connected");
        throw;
    }

    PeerPtr peer;
    try
    {
        peer = subscribe(device);
    }
    catch (...)
    {
        client.removeDevice(device);
        throw;
    }
    {
        std::scoped_lock lock(mutex);
        peers.emplace(peer->serial, peer);
        if (peersToFetch.size() < MaxWaiting)
            peersToFetch.push_back(peer);
        hearsChanged = true;
    }
    changed.notify_all();
    return peer->name;
}

Chat::PeerPtr Chat::subscribe(const DevicePtr& device)
{
    const auto info = device.getInfo();
    const std::string peerSerial = info.getSerialNumber();
    if (info.getManufacturer() != manufacturer || peerSerial.empty() || clean(peerSerial) != peerSerial)
        throw NotAPeer("not_a_peer");
    if (peerSerial == serial)
        throw NotAPeer("myself");
    if (isKnown(peerSerial))
        throw NotAPeer("already_connected");

    MirroredSignalConfigPtr peerOutbox;
    for (const auto& signal : device.getSignals())
    {
        if (signal.getLocalId() == "outbox")
            peerOutbox = signal.asPtrOrNull<IMirroredSignalConfig>();
    }
    if (!peerOutbox.assigned())
        throw NotAPeer("not_a_peer");

    const auto subscribed = std::make_shared<std::promise<void>>();
    const auto once = std::make_shared<std::once_flag>();
    peerOutbox.getOnSubscribeComplete() += [subscribed, once](MirroredSignalConfigPtr&, SubscriptionEventArgsPtr&)
    { std::call_once(*once, [&subscribed] { subscribed->set_value(); }); };
    const auto reader = PacketReader(peerOutbox);
    if (subscribed->get_future().wait_for(SubscribeTimeout) != std::future_status::ready)
        DAQ_THROW_EXCEPTION(GeneralErrorException, "The peer did not confirm the subscription");
    return std::make_shared<Peer>(Peer{peerSerial, cleanName(device.getName()), device, reader});
}

void Chat::fetchHistories()
{
    while (true)
    {
        PeerPtr peer;
        {
            std::unique_lock lock(mutex);
            changed.wait(lock, [this] { return closing || !peersToFetch.empty(); });
            if (closing)
                return;
            peer = peersToFetch.front();
            peersToFetch.pop_front();
        }
        try
        {
            fetchHistory(peer->device);
        }
        catch (const std::exception& e)
        {
            LOG_W("No history from {}: {}", peer->name, clean(e.what()));
        }
    }
}

void Chat::fetchHistory(const DevicePtr& device)
{
    // Older versions of the app don't have it.
    if (!device.hasProperty("History"))
        return;

    const FunctionPtr fetch = device.getPropertyValue("History");
    const StringPtr data = fetch.call();
    const auto messages = history->merge(data.toStdString());
    if (!messages.empty())
        addEvent(encode("event", "history_merged", "messages", messages));
}

void Chat::exchangeMessages()
{
    while (!closing)
    {
        std::deque<Message> messages;
        {
            std::unique_lock lock(mutex);
            changed.wait_for(lock, PollInterval, [this] { return closing || !messagesToSend.empty() || hearsChanged; });
            messages.swap(messagesToSend);
        }
        try
        {
            for (const auto& message : messages)
            {
                if (message.kind == Message::Kind::Text)
                    sendText(message);
                else
                    sendReaction(message);
            }
            for (const auto& peer : getPeers())
                pollPeer(peer);
            sendHears();
            sendEvents();
            showLines();
        }
        catch (const std::exception& e)
        {
            LOG_W("Could not exchange messages: {}", e.what());
        }
    }
}

void Chat::sendText(const Message& message)
{
    // Kept before it is sent, so a peer that connects in between doesn't miss it.
    Entry entry{serial, name, message.time, message.text};
    history->add(entry);
    sendData(encode("time", message.time, "text", message.text, "number", ++sentCount));
    addEvent(encode("event", "message", "own", true, "alone", isAlone(), "message", entry));
}

void Chat::sendReaction(const Message& reaction)
{
    const auto* kind = reaction.isRemoval ? "took_back" : "reaction";
    sendData(encode(kind, reaction.text, "serial", reaction.author, "time", reaction.time, "number", ++sentCount));
    addReaction(serial, name, reaction, true);
}

void Chat::sendHears()
{
    std::vector<std::string> serials;
    {
        std::scoped_lock lock(mutex);
        if (!std::exchange(hearsChanged, false))
            return;
        for (const auto& [peerSerial, _] : peers)
            serials.push_back(peerSerial);
    }
    sendData(encode("hears", serials, "number", ++sentCount));
}

void Chat::sendData(const std::string& data)
{
    const auto packet = DataPacket(outbox.getDescriptor(), data.size(), 0);
    std::memcpy(packet.getRawData(), data.data(), data.size());
    outbox.sendPacket(packet);
}

void Chat::pollPeer(const PeerPtr& peer)
{
    bool connected = true;
    try
    {
        // Checked before reading, so the last messages of a peer that left still arrive.
        for (const auto& [_, status] : peer->device.getConnectionStatusContainer().getStatuses())
            connected = connected && status.getValue() == "Connected";

        for (const auto& packet : peer->reader.readAll())
        {
            const auto dataPacket = packet.asPtrOrNull<IDataPacket>();
            const auto* data = dataPacket.assigned() ? static_cast<const char*>(dataPacket.getRawData()) : nullptr;
            if (data != nullptr && dataPacket.getRawDataSize() <= MaxMessageSize)
                receive(peer, decode(std::string(data, dataPacket.getRawDataSize())));
        }
    }
    catch (const std::exception& e)
    {
        connected = false;
        LOG_W("Dropping {}: {}", peer->name, clean(e.what()));
    }
    if (connected)
        return;

    setHearsMe(peer, false);
    {
        std::scoped_lock lock(mutex);
        peers.erase(peer->serial);
        devicesToRemove.push_back(peer->device);
        hearsChanged = true;
    }
    changed.notify_all();
}

void Chat::receive(const PeerPtr& peer, const Message& message)
{
    if (message.kind == Message::Kind::Text)
    {
        Entry entry{peer->serial, peer->name, message.time, message.text};
        if (history->add(entry))
            addEvent(encode("event", "message", "own", false, "alone", false, "message", entry));
    }
    else if (message.kind == Message::Kind::Reaction)
    {
        if (history->react(peer->serial, message) || !history->find(message.author, message.time))
            addReaction(peer->serial, peer->name, message, false);
    }
    else if (message.kind == Message::Kind::Hears)
        setHearsMe(peer, std::count(message.serials.begin(), message.serials.end(), serial) > 0);
}

void Chat::setHearsMe(const PeerPtr& peer, bool hearsMe)
{
    if (peer->hearsMe == hearsMe)
        return;
    {
        std::scoped_lock lock(mutex);
        peer->hearsMe = hearsMe;
        // The peer missed any list that was sent before it heard this one.
        hearsChanged = hearsChanged || hearsMe;
    }
    addEvent(encode("event", hearsMe ? "joined" : "left", "serial", peer->serial, "name", peer->name));
}

void Chat::sendEvents()
{
    std::deque<std::string> waiting;
    {
        std::scoped_lock lock(mutex);
        waiting.swap(events);
    }
    while (!waiting.empty() && onEvent(waiting.front()))
        waiting.pop_front();

    std::scoped_lock lock(mutex);
    events.insert(events.begin(), waiting.begin(), waiting.end());
    if (events.size() > MaxWaitingEvents)
        events.erase(events.begin(), events.end() - MaxWaitingEvents);
}

// Returns the message as the app shows an earlier one, in local time.
static std::string formatLine(const Entry& entry)
{
    std::tm sent{};
    std::tm now{};
    const auto time = static_cast<std::time_t>(entry.time);
    const auto today = std::time(nullptr);
#ifdef _WIN32
    localtime_s(&sent, &time);
    localtime_s(&now, &today);
#else
    localtime_r(&time, &sent);
    localtime_r(&today, &now);
#endif
    const bool isToday = sent.tm_year == now.tm_year && sent.tm_yday == now.tm_yday;
    const auto when = isToday ? fmt::format("{:%H:%M}", sent) : fmt::format("{:%Y-%m-%d %H:%M}", sent);
    auto line = shorten(fmt::format("[{}] {}: {}", when, entry.name, entry.text), MaxLineLength);
    for (const auto& [emoji, serials] : entry.reactions)
        line += fmt::format("  {} {}", padEmoji(emoji), serials.size());
    return line;
}

void Chat::showLines()
{
    const auto now = std::chrono::steady_clock::now();
    if (now < nextLines || !history->hasChanged.exchange(false))
        return;

    std::vector<std::string> lines;
    for (const auto& entry : history->last(MaxLines))
        lines.push_back(formatLine(entry));
    if (lines == shownLines)
        return;

    nextLines = now + LinesInterval;
    if (onLines(lines))
        shownLines = lines;
    else
        history->hasChanged = true;
}

void Chat::addEvent(const std::string& event)
{
    std::scoped_lock lock(mutex);
    events.push_back(event);
}

void Chat::addReaction(const std::string& peerSerial, const std::string& peerName, const Message& reaction, bool own)
{
    const auto json = JsonSerializer();
    json.startObject();
    writeFields(json, "event", "reaction", "serial", peerSerial, "name", peerName);
    writeFields(json, "emoji", reaction.text, "removed", reaction.isRemoval);
    writeFields(json, "message", history->find(reaction.author, reaction.time), "own", own, "alone", own && isAlone());
    json.endObject();
    addEvent(json.getOutput());
}

std::vector<Chat::PeerPtr> Chat::getPeers()
{
    std::scoped_lock lock(mutex);
    std::vector<PeerPtr> all;
    for (const auto& [_, peer] : peers)
        all.push_back(peer);
    return all;
}

bool Chat::isKnown(const std::string& peerSerial)
{
    std::scoped_lock lock(mutex);
    return peers.count(peerSerial) > 0;
}

// Returns whether nobody hears this user.
bool Chat::isAlone()
{
    const auto all = getPeers();
    return std::none_of(all.begin(), all.end(), [](const PeerPtr& peer) { return peer->hearsMe; });
}

END_NAMESPACE_CHAT_MODULE
