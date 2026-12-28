#pragma once

#include "CoreMinimal.h"
#include "Subsystems/GameInstanceSubsystem.h"
#include "iOSDebuggerSubsystem.generated.h"

class FViewport;
class IConsoleObject;

/**
 * Modular, zero-coupling UI debugging subsystem for iOSDebugger.
 * Automatically initializes with any UE5 GameInstance and logs viewport, DPI scale,
 * SafeZone, active UMG widgets, and optional iOS foldable hinge posture changes.
 */
UCLASS()
class IOSDEBUGGERBRIDGE_API UiOSDebuggerSubsystem : public UGameInstanceSubsystem
{
	GENERATED_BODY()

public:
	virtual void Initialize(FSubsystemCollectionBase& Collection) override;
	virtual void Deinitialize() override;

	/** Logs a full UI state snapshot with [iOSDebugger][UI] prefix. */
	UFUNCTION(BlueprintCallable, Category = "iOSDebugger")
	void DumpUIState(const FString& Reason = TEXT("Manual")) const;

	/** Walks visible UMG widgets and logs screen bounds + SafeZone/crease overlap flags. */
	UFUNCTION(BlueprintCallable, Category = "iOSDebugger")
	void DumpWidgetTree() const;

	/** Returns a single-line formatted summary of current UI state. */
	UFUNCTION(BlueprintCallable, Category = "iOSDebugger")
	FString GetUIStateSummary() const;

	/** Returns hinge angle in degrees on supported iOS foldables, or -1 if unavailable. */
	UFUNCTION(BlueprintCallable, Category = "iOSDebugger")
	float GetHingeAngleDegrees() const;

	/** Returns current posture name (Closed/HalfOpen/Open + Portrait/Landscape, or Portrait/Landscape). */
	UFUNCTION(BlueprintCallable, Category = "iOSDebugger")
	FString GetPostureName() const;

private:
	FDelegateHandle ViewportResizedHandle;
	TArray<IConsoleObject*> ConsoleCommands;
	FIntPoint LastLoggedSize = FIntPoint::ZeroValue;
	FString LastLoggedPosture;

	void RegisterConsoleCommands();
	void UnregisterConsoleCommands();
	void RegisterHingeObserver();
	void UnregisterHingeObserver();
	void OnViewportResized(FViewport* Viewport, uint32 Unused);
};
