using UnrealBuildTool;

public class AgentViewerUE : ModuleRules
{
    public AgentViewerUE(ReadOnlyTargetRules Target) : base(Target)
    {
        PCHUsage = PCHUsageMode.UseExplicitOrSharedPCHs;
        PrivateDependencyModuleNames.AddRange(new string[]
        {
            "Core",
            "CoreUObject",
            "Engine",
            "Projects",
            "PythonScriptPlugin"
        });
    }
}
