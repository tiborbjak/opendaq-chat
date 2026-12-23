#include "chat_module_impl.h"
#include "chat_fb_impl.h"

#include <coretypes/version_info_factory.h>

BEGIN_NAMESPACE_CHAT_MODULE

ChatModule::ChatModule(ContextPtr ctx)
    : Module("OpenDAQChatModule", daq::VersionInfo(CHAT_MODULE_VERSION), std::move(ctx), "OpenDAQChatModule")
{
}

DictPtr<IString, IFunctionBlockType> ChatModule::onGetAvailableFunctionBlockTypes()
{
    const auto type = ChatFbImpl::CreateType(moduleInfo);
    return Dict<IString, IFunctionBlockType>({{type.getId(), type}});
}

FunctionBlockPtr ChatModule::onCreateFunctionBlock(const StringPtr& id,
                                                   const ComponentPtr& parent,
                                                   const StringPtr& localId,
                                                   const PropertyObjectPtr& config)
{
    if (id == ChatFbImpl::CreateType(moduleInfo).getId())
        return createWithImplementation<IFunctionBlock, ChatFbImpl>(moduleInfo, context, parent, localId, config);

    DAQ_THROW_EXCEPTION(NotFoundException, "Function block not found");
}

END_NAMESPACE_CHAT_MODULE
