#pragma once
#include "messages.h"

#include <atomic>
#include <mutex>
#include <optional>
#include <utility>

BEGIN_NAMESPACE_CHAT_MODULE

// The serial numbers of those who reacted, for each emoji in the order they were first used.
using Reactions = std::vector<std::pair<std::string, std::vector<std::string>>>;

/*!
 * @brief A message in the history. The author, the time and the text make it unique.
 */
struct Entry
{
    std::string serial;
    std::string name;
    double time{0};
    std::string text;
    Reactions reactions;
    // Whether `merge` has returned it.
    bool isShown{false};
};

/*!
 * @brief Writes the message as frontends get it, with a count for each emoji.
 */
void writeValue(const SerializerPtr& json, const Entry& entry);

/*!
 * @brief Writes the message, or an empty object when there is none.
 */
void writeValue(const SerializerPtr& json, const std::optional<Entry>& entry);

/*!
 * @brief The last messages of the room, by time. What other peers return of it is untrusted.
 *
 * Can be used from any thread, and calls nothing while it is locked.
 */
class History
{
public:
    /*!
     * @brief Keeps a message that was just sent or received, and fills in the reactions if a merge has brought some.
     * @return False if a merge has already shown it.
     */
    bool add(Entry& entry);

    /*!
     * @brief Adds what a peer returned.
     * @return The newest of the messages that weren't known.
     * @throws DaqException when the data isn't a list of messages.
     */
    std::vector<Entry> merge(const std::string& data);

    /*!
     * @brief Adds or removes the reaction of the peer with this serial number.
     * @return Whether that changed anything.
     */
    bool react(const std::string& serial, const Message& reaction);
    bool hasReacted(const std::string& serial, const Message& reaction);

    /*!
     * @brief Returns the message with this author and time as it is now.
     */
    std::optional<Entry> find(const std::string& author, double time);

    std::vector<Entry> last(Int count);

    /*!
     * @brief Returns the newest messages that fit into the size limit, for other peers.
     *
     * Reactions are left out before messages.
     */
    std::string dump();

    // Set on every change, for whoever shows the messages.
    std::atomic<bool> hasChanged{false};

private:
    std::vector<Entry>::iterator findMessage(const std::string& author, double time);
    void insert(Entry entry);

    std::mutex mutex;
    std::vector<Entry> entries;
};

END_NAMESPACE_CHAT_MODULE
