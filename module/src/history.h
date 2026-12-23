#pragma once
#include "messages.h"

#include <mutex>

BEGIN_NAMESPACE_CHAT_MODULE

/*!
 * @brief A message in the history. The author, the time and the text make it unique.
 */
struct Entry
{
    std::string serial;
    std::string name;
    double time{0};
    std::string text;
    // Whether `merge` has returned it.
    bool isShown{false};
};

/*!
 * @brief Writes the message as frontends get it.
 */
void writeValue(const SerializerPtr& json, const Entry& entry);

/*!
 * @brief The last messages of the room, by time. What other peers return of it is untrusted.
 *
 * Can be used from any thread, and calls nothing while it is locked.
 */
class History
{
public:
    /*!
     * @brief Keeps a message that was just sent or received.
     * @return False if a merge has already shown it.
     */
    bool add(const Entry& entry);

    /*!
     * @brief Adds what a peer returned.
     * @return The newest of the messages that weren't known.
     * @throws DaqException when the data isn't a list of messages.
     */
    std::vector<Entry> merge(const std::string& data);

    std::string last(Int count);

    /*!
     * @brief Returns the newest messages that fit into the size limit, for other peers.
     */
    std::string dump();

private:
    void insert(Entry entry);

    std::mutex mutex;
    std::vector<Entry> entries;
};

END_NAMESPACE_CHAT_MODULE
