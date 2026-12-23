#pragma once
#include "chat.h"
#include "common.h"

#include <opendaq/function_block_impl.h>

BEGIN_NAMESPACE_CHAT_MODULE

/*!
 * @brief One user in a chat room.
 *
 * `Send`, `Connect` and `React` return at once whether the arguments are valid.
 * `Who` and `History` return a JSON list, of the people and of the last messages.
 * What happens is sent as one JSON string each on the signal `events`, and `Chat` has the last messages for people to read.
 */
class ChatFbImpl final : public FunctionBlock
{
public:
    ChatFbImpl(const ModuleInfoPtr& moduleInfo,
               const ContextPtr& ctx,
               const ComponentPtr& parent,
               const StringPtr& localId,
               const PropertyObjectPtr& config);

    static FunctionBlockTypePtr CreateType(const ModuleInfoPtr& moduleInfo);

protected:
    void removedNoLock() override;

private:
    void initProperties();

    std::shared_ptr<Chat> chat;
};

END_NAMESPACE_CHAT_MODULE
