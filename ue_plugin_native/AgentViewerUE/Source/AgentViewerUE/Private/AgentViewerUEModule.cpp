#include "Modules/ModuleManager.h"
#include "IPythonScriptPlugin.h"
#include "Containers/Ticker.h"
#include "Logging/LogMacros.h"

class FAgentViewerUEModule : public IModuleInterface
{
public:
    virtual void StartupModule() override
    {
        TickHandle = FTSTicker::GetCoreTicker().AddTicker(
            FTickerDelegate::CreateRaw(this, &FAgentViewerUEModule::TryStartBridge), 0.25f);
    }

    virtual void ShutdownModule() override
    {
        if (TickHandle.IsValid())
        {
            FTSTicker::GetCoreTicker().RemoveTicker(TickHandle);
            TickHandle.Reset();
        }
    }

private:
    FTSTicker::FDelegateHandle TickHandle;

    bool TryStartBridge(float DeltaTime)
    {
        IPythonScriptPlugin* Python = IPythonScriptPlugin::Get();
        if (Python == nullptr || !Python->IsPythonAvailable())
        {
            return true;
        }
        const bool bExecuted = Python->ExecPythonCommand(
            TEXT("import os\n")
            TEXT("if os.environ.get('AGENTVIEWER_UE_BRIDGE_DISABLE','').lower() not in ('1','true','yes'):\n")
            TEXT("    import av_ue_bridge\n")
            TEXT("    av_ue_bridge.start_from_environment()"));
        UE_LOG(LogTemp, Display, TEXT("[AgentViewerUE] native module requested Python bridge start (executed=%d)"), bExecuted ? 1 : 0);
        return false;
    }
};

IMPLEMENT_MODULE(FAgentViewerUEModule, AgentViewerUE)
