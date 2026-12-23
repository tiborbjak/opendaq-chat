#pragma once
#include "history.h"

#include <opendaq/instance_builder_ptr.h>
#include <opendaq/instance_ptr.h>
#include <opendaq/logger_component_ptr.h>
#include <opendaq/packet_reader_ptr.h>
#include <opendaq/signal_config_ptr.h>

#include <atomic>
#include <chrono>
#include <condition_variable>
#include <deque>
#include <functional>
#include <map>
#include <memory>
#include <mutex>
#include <thread>

BEGIN_NAMESPACE_CHAT_MODULE

/*!
 * @brief Another user in the room that this one is connected to.
 */
struct Peer
{
    std::string serial;
    std::string name;
    DevicePtr device;
    PacketReaderPtr reader;
    bool hearsMe{false};
};

struct ChatConfig
{
    std::string name;
    std::string manufacturer;
    std::vector<Int> ports;
    bool discovery;
    std::string logFile;
};

/*!
 * @brief One user in a room, with openDAQ instances of its own.
 *
 * Peers connect to the server instance, whose root device has the signal `outbox`.
 * The client instance connects to the peers, so they don't appear in the tree of either the server or the host.
 *
 * One thread finds and connects peers and one fetches their history, which can block for seconds.
 * The third sends, receives and reports events.
 * `mutex` is never held while a component or a handler is called, so the public functions never wait for either.
 */
class Chat
{
public:
    // Every manufacturer starts with this, which keeps real devices out of any room.
    static constexpr const char* RoomPrefix = "opendaq-chat";

    // Returns false when nobody listens, and then gets the event again later.
    using EventHandler = std::function<bool(const std::string& event)>;
    // Gets the last messages as people read them when they have changed. Returns false to get them again later.
    using LinesHandler = std::function<bool(const std::vector<std::string>& lines)>;

    /*!
     * @brief Serves on the first of the ports that is free, and looks for peers.
     * @throws InvalidParameterException when the manufacturer doesn't have the prefix.
     */
    Chat(const ContextPtr& hostContext, const ChatConfig& config, EventHandler onEvent, LinesHandler onLines);
    ~Chat();

    void close();

    // These return false when the argument isn't valid or too much is waiting already.
    bool send(const std::string& text);
    bool connect(const std::string& address);
    // The same reaction again takes it back.
    bool react(const std::string& author, double time, const std::string& emoji);
    std::string who();
    std::string getHistory(Int count);

    const std::string name;
    const std::string serial;
    Int port{0};

private:
    using PeerPtr = std::shared_ptr<Peer>;

    void startServer(const InstanceBuilderPtr& builder, const std::vector<Int>& ports);
    template <typename T>
    bool enqueue(std::deque<T>& queue, const T& item);

    void managePeers();
    void scan();
    void connectTo(const std::string& address);
    std::string addPeer(const std::string& connectionString);
    PeerPtr subscribe(const DevicePtr& device);

    void fetchHistories();
    void fetchHistory(const DevicePtr& device);

    void exchangeMessages();
    void sendText(const Message& message);
    void sendReaction(const Message& reaction);
    void sendHears();
    void sendData(const std::string& data);
    void pollPeer(const PeerPtr& peer);
    void receive(const PeerPtr& peer, const Message& message);
    void setHearsMe(const PeerPtr& peer, bool hearsMe);
    void sendEvents();
    void showLines();
    void addEvent(const std::string& event);
    void addReaction(const std::string& peerSerial, const std::string& peerName, const Message& reaction, bool own);
    std::vector<PeerPtr> getPeers();
    bool isKnown(const std::string& peerSerial);
    bool isAlone();

    const std::string manufacturer;
    const bool discovery;
    const EventHandler onEvent;
    const LinesHandler onLines;
    LoggerComponentPtr loggerComponent;

    InstancePtr server;
    InstancePtr client;
    SignalConfigPtr outbox;
    Int sentCount{0};
    std::vector<std::string> shownLines;
    std::chrono::steady_clock::time_point nextLines;
    // Shared with the function that peers call.
    const std::shared_ptr<History> history = std::make_shared<History>();

    std::mutex mutex;
    std::condition_variable changed;
    std::atomic<bool> closing{false};
    bool hearsChanged{false};
    std::map<std::string, PeerPtr> peers;
    std::deque<Message> messagesToSend;
    std::deque<std::string> addresses;
    std::deque<DevicePtr> devicesToRemove;
    std::deque<PeerPtr> peersToFetch;
    std::deque<std::string> events;

    std::thread manageThread;
    std::thread historyThread;
    std::thread messageThread;
};

END_NAMESPACE_CHAT_MODULE
