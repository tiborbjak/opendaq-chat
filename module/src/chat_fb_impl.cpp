#include "chat_fb_impl.h"

#include <coreobjects/argument_info_factory.h>
#include <coreobjects/callable_info_factory.h>
#include <opendaq/binary_data_packet_factory.h>
#include <opendaq/component_type_private.h>
#include <opendaq/data_descriptor_factory.h>

#include <cstring>
#include <numeric>

BEGIN_NAMESPACE_CHAT_MODULE

static constexpr int FirstPort = 7420;
static constexpr int PortsToTry = 20;

ChatFbImpl::ChatFbImpl(const ModuleInfoPtr& moduleInfo,
                       const ContextPtr& ctx,
                       const ComponentPtr& parent,
                       const StringPtr& localId,
                       const PropertyObjectPtr& config)
    : FunctionBlock(CreateType(moduleInfo), ctx, parent, localId)
{
    initComponentStatus();

    const auto settings = type.createDefaultConfig();
    for (const auto& property : settings.getAllProperties())
    {
        const auto name = property.getName();
        if (config.assigned() && config.hasProperty(name))
            settings.setPropertyValue(name, config.getPropertyValue(name));
    }

    const std::string room = settings.getPropertyValue("Room");
    const Int port = settings.getPropertyValue("Port");
    std::vector<Int> ports(port == 0 ? PortsToTry : 1);
    std::iota(ports.begin(), ports.end(), port == 0 ? FirstPort : port);

    const auto descriptor = DataDescriptorBuilder().setSampleType(SampleType::String).build();
    const auto events = createAndAddSignal("events", descriptor);
    const auto sendEvent = [events, descriptor](const std::string& event)
    {
        if (events.getConnections().empty())
            return false;

        const auto packet = BinaryDataPacket(nullptr, descriptor, event.size());
        std::memcpy(packet.getRawData(), event.data(), event.size());
        events.sendPacket(packet);
        return true;
    };

    const ChatConfig chatConfig{settings.getPropertyValue("Name"),
                                std::string(Chat::RoomPrefix) + (room.empty() ? "" : "-" + room),
                                ports,
                                settings.getPropertyValue("Discovery"),
                                settings.getPropertyValue("LogFile")};
    // It can be set as soon as the chat exists.
    objPtr.addProperty(
        ListPropertyBuilder("Chat", List<IString>()).setDescription("The last messages, for people to read").setReadOnly(true).build());
    // A strong reference would keep the function block alive.
    const auto showLines = [block = this->template getWeakRefInternal<IPropertyObjectProtected>()](const std::vector<std::string>& lines)
    {
        const auto properties = block.getRef();
        if (!properties.assigned())
            return false;

        auto list = List<IString>();
        for (const auto& line : lines)
            list.pushBack(line);
        properties.setProtectedPropertyValue("Chat", list);
        return true;
    };
    chat = std::make_shared<Chat>(ctx, chatConfig, sendEvent, showLines);
    initProperties();
}

FunctionBlockTypePtr ChatFbImpl::CreateType(const ModuleInfoPtr& moduleInfo)
{
    const auto config = PropertyObject();
    config.addProperty(StringPropertyBuilder("Name", "anonymous").setDescription("The name that others see").build());
    config.addProperty(StringPropertyBuilder("Room", "").setDescription("Only peers with the same text meet").build());
    config.addProperty(IntPropertyBuilder("Port", 0)
                           .setMinValue(0)
                           .setMaxValue(65535)
                           .setDescription("The port to serve on, or 0 for the first free one from 7420 up")
                           .build());
    config.addProperty(BoolPropertyBuilder("Discovery", True).setDescription("Whether to look for peers and be found").build());
    config.addProperty(
        StringPropertyBuilder("LogFile", "").setDescription("Where the chat's own openDAQ instances write their log, if anywhere").build());

    const auto fbType = FunctionBlockType("OpenDAQChat", "Chat", "Joins a chat room on the local network", config);
    checkErrorInfo(fbType.asPtr<IComponentTypePrivate>(true)->setModuleInfo(moduleInfo));
    return fbType;
}

void ChatFbImpl::initProperties()
{
    objPtr.addProperty(StringPropertyBuilder("UserName", chat->name).setReadOnly(true).build());
    objPtr.addProperty(StringPropertyBuilder("Serial", chat->serial).setReadOnly(true).build());
    objPtr.addProperty(IntPropertyBuilder("Port", chat->port).setReadOnly(true).build());

    // The functions can outlive the function block.
    const std::weak_ptr<Chat> weakChat = chat;
    const auto addFunction = [this](const StringPtr& name, const CallableInfoPtr& info, const FunctionPtr& function)
    {
        objPtr.addProperty(FunctionPropertyBuilder(name, info).setReadOnly(true).build());
        objPtr.asPtr<IPropertyObjectProtected>(true).setProtectedPropertyValue(name, function);
    };

    const auto addCommand = [&](const StringPtr& name, const StringPtr& argument, bool (Chat::*command)(const std::string&))
    {
        const auto function = Function(
            [weakChat, command](const StringPtr& value)
            {
                const auto chat = weakChat.lock();
                return chat && (*chat.*command)(value);
            });
        addFunction(name, FunctionInfo(ctBool, List<IArgumentInfo>(ArgumentInfo(argument, ctString))), function);
    };
    addCommand("Send", "Text", &Chat::send);
    addCommand("Connect", "Address", &Chat::connect);

    const auto react = Function(
        [weakChat](const StringPtr& serial, const BaseObjectPtr& time, const StringPtr& emoji)
        {
            const auto chat = weakChat.lock();
            return chat && chat->react(serial, time, emoji);
        });
    const auto reactArguments =
        List<IArgumentInfo>(ArgumentInfo("Serial", ctString), ArgumentInfo("Time", ctFloat), ArgumentInfo("Emoji", ctString));
    addFunction("React", FunctionInfo(ctBool, reactArguments), react);

    const auto who = Function(
        [weakChat]
        {
            const auto chat = weakChat.lock();
            return String(chat ? chat->who() : "[]");
        });
    addFunction("Who", FunctionInfo(ctString), who);

    const auto history = Function(
        [weakChat](Int count)
        {
            const auto chat = weakChat.lock();
            return String(chat ? chat->getHistory(count) : "[]");
        });
    addFunction("History", FunctionInfo(ctString, List<IArgumentInfo>(ArgumentInfo("Count", ctInt))), history);
}

// Without the lock, as a reader of the events may be waiting for it.
void ChatFbImpl::removedNoLock()
{
    if (chat)
        chat->close();
    FunctionBlock::removedNoLock();
}

END_NAMESPACE_CHAT_MODULE
