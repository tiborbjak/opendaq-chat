#pragma once
#include "common.h"

#include <opendaq/module_impl.h>

BEGIN_NAMESPACE_CHAT_MODULE

class ChatModule final : public Module
{
public:
    explicit ChatModule(ContextPtr ctx);

    DictPtr<IString, IFunctionBlockType> onGetAvailableFunctionBlockTypes() override;
    FunctionBlockPtr onCreateFunctionBlock(const StringPtr& id,
                                           const ComponentPtr& parent,
                                           const StringPtr& localId,
                                           const PropertyObjectPtr& config) override;
};

END_NAMESPACE_CHAT_MODULE
