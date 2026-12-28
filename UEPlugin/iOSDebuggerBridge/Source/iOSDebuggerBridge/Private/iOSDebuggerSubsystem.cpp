#include "iOSDebuggerSubsystem.h"
#include "iOSDebuggerBridge.h"

#include "Async/Async.h"
#include "Blueprint/UserWidget.h"
#include "Blueprint/WidgetTree.h"
#include "Components/Widget.h"
#include "Engine/Engine.h"
#include "Engine/GameViewportClient.h"
#include "Engine/UserInterfaceSettings.h"
#include "Engine/World.h"
#include "Framework/Application/SlateApplication.h"
#include "GenericPlatform/GenericApplication.h"
#include "HAL/IConsoleManager.h"
#include "Layout/Geometry.h"
#include "UObject/UObjectIterator.h"
#include "UnrealClient.h"

#include <atomic>

#if PLATFORM_IOS && !PLATFORM_TVOS && !PLATFORM_VISIONOS
#include "IOS/IOSAppDelegate.h"
#import <UIKit/UIKit.h>
#endif

static TAutoConsoleVariable<int32> CVarIOSDbgLogUI(
	TEXT("iOSDbg.LogUI"),
#if UE_BUILD_SHIPPING
	0,
#else
	1,
#endif
	TEXT("Enable automatic [iOSDebugger][UI] logging on viewport resize or foldable posture change (0/1)."),
	ECVF_Default);

namespace iOSDebuggerInternal
{
	static std::atomic<int32> HingeStatus{ 0 };
	static std::atomic<float> HingeAngleRad{ -1.0f };

#if PLATFORM_IOS && !PLATFORM_TVOS && !PLATFORM_VISIONOS
	static id<UIInteraction> ActiveInteraction = nil;
	static UIView* ActiveTargetView = nil;
#endif

	struct FResPreset
	{
		const TCHAR* Name;
		int32 Width;
		int32 Height;
	};

	static const FResPreset GPresets[] =
	{
		{ TEXT("duo_cover_p"),  1398, 2034 },
		{ TEXT("duo_cover_l"),  2034, 1398 },
		{ TEXT("duo_open_p"),   2007, 2853 },
		{ TEXT("duo_open_l"),   2853, 2007 },
		{ TEXT("iphone16pm_p"), 1320, 2868 },
		{ TEXT("iphone16pm_l"), 2868, 1320 },
		{ TEXT("iphone16p_p"),  1179, 2556 },
		{ TEXT("iphone16p_l"),  2556, 1179 },
		{ TEXT("iphonex_p"),    1125, 2436 },
		{ TEXT("iphonex_l"),    2436, 1125 },
		{ TEXT("ipadair_p"),    1640, 2360 },
		{ TEXT("ipadair_l"),    2360, 1640 },
	};

	static FIntPoint GetCurrentViewportIntSize(const UWorld* World)
	{
		if (World && World->GetGameViewport() && World->GetGameViewport()->Viewport)
		{
			return World->GetGameViewport()->Viewport->GetSizeXY();
		}
		if (GEngine && GEngine->GameViewport && GEngine->GameViewport->Viewport)
		{
			return GEngine->GameViewport->Viewport->GetSizeXY();
		}
		return FIntPoint::ZeroValue;
	}
}

void UiOSDebuggerSubsystem::Initialize(FSubsystemCollectionBase& Collection)
{
	Super::Initialize(Collection);

	ViewportResizedHandle = FViewport::ViewportResizedEvent.AddUObject(this, &UiOSDebuggerSubsystem::OnViewportResized);
	RegisterConsoleCommands();
	RegisterHingeObserver();

	LastLoggedSize = iOSDebuggerInternal::GetCurrentViewportIntSize(GetWorld());
	LastLoggedPosture = GetPostureName();

	if (CVarIOSDbgLogUI.GetValueOnGameThread() != 0)
	{
		DumpUIState(TEXT("Init"));
	}
}

void UiOSDebuggerSubsystem::Deinitialize()
{
	UnregisterHingeObserver();
	UnregisterConsoleCommands();

	if (ViewportResizedHandle.IsValid())
	{
		FViewport::ViewportResizedEvent.Remove(ViewportResizedHandle);
		ViewportResizedHandle.Reset();
	}

	Super::Deinitialize();
}

float UiOSDebuggerSubsystem::GetHingeAngleDegrees() const
{
	const float Rad = iOSDebuggerInternal::HingeAngleRad.load(std::memory_order_relaxed);
	return (Rad < 0.0f) ? -1.0f : FMath::RadiansToDegrees(Rad);
}

FString UiOSDebuggerSubsystem::GetPostureName() const
{
	const FIntPoint Size = iOSDebuggerInternal::GetCurrentViewportIntSize(GetWorld());
	const bool bPortrait = (Size.Y >= Size.X);
	const FString OrientStr = bPortrait ? TEXT("Portrait") : TEXT("Landscape");

	const int32 Status = iOSDebuggerInternal::HingeStatus.load(std::memory_order_relaxed);
	switch (Status)
	{
	case 1:
		return bPortrait ? TEXT("ClosedPortrait") : TEXT("ClosedLandscape");
	case 2:
		return bPortrait ? TEXT("Book") : TEXT("Tent");
	case 3:
		return bPortrait ? TEXT("OpenPortrait") : TEXT("OpenLandscape");
	default:
		return (Size.X > 0 && Size.Y > 0) ? OrientStr : TEXT("Unknown");
	}
}

FString UiOSDebuggerSubsystem::GetUIStateSummary() const
{
	const UWorld* World = GetWorld();
	const FIntPoint Size = iOSDebuggerInternal::GetCurrentViewportIntSize(World);
	const FString OrientStr = (Size.Y >= Size.X) ? TEXT("Portrait") : TEXT("Landscape");

	float DPIScale = 1.0f;
	if (Size.X > 0 && Size.Y > 0)
	{
		if (const UUserInterfaceSettings* UISettings = GetDefault<UUserInterfaceSettings>())
		{
			DPIScale = UISettings->GetDPIScaleBasedOnSize(Size);
		}
	}

	FMargin SafeMargin(0.0f);
	if (FSlateApplication::IsInitialized() && Size.X > 0 && Size.Y > 0)
	{
		FDisplayMetrics Metrics;
		FSlateApplication::Get().GetCachedDisplayMetrics(Metrics);
		SafeMargin = FMargin(
			Metrics.TitleSafePaddingSize.X,
			Metrics.TitleSafePaddingSize.Y,
			Metrics.TitleSafePaddingSize.Z,
			Metrics.TitleSafePaddingSize.W);
	}

	TArray<FString> VisibleWidgets;
	for (TObjectIterator<UUserWidget> It; It; ++It)
	{
		const UUserWidget* Widget = *It;
		if (!IsValid(Widget) || Widget->HasAnyFlags(RF_ClassDefaultObject))
		{
			continue;
		}
		if (World && Widget->GetWorld() != World)
		{
			continue;
		}
		if (Widget->IsInViewport() && Widget->IsVisible())
		{
			VisibleWidgets.Add(Widget->GetClass()->GetName());
			if (VisibleWidgets.Num() >= 8)
			{
				break;
			}
		}
	}

	const FString WidgetList = VisibleWidgets.Num() > 0 ? FString::Join(VisibleWidgets, TEXT(",")) : TEXT("None");
	return FString::Printf(
		TEXT("Posture=%s Hinge=%.1f Viewport=%dx%d Orientation=%s DPIScale=%.3f SafeZone=(L=%.1f,T=%.1f,R=%.1f,B=%.1f) Widgets=[%s]"),
		*GetPostureName(),
		GetHingeAngleDegrees(),
		Size.X,
		Size.Y,
		*OrientStr,
		DPIScale,
		SafeMargin.Left,
		SafeMargin.Top,
		SafeMargin.Right,
		SafeMargin.Bottom,
		*WidgetList);
}

void UiOSDebuggerSubsystem::DumpUIState(const FString& Reason) const
{
	UE_LOG(LogiOSDebuggerUI, Log, TEXT("[iOSDebugger][UI] Reason=%s %s"), *Reason, *GetUIStateSummary());
}

void UiOSDebuggerSubsystem::DumpWidgetTree() const
{
	const UWorld* World = GetWorld();
	const FIntPoint Size = iOSDebuggerInternal::GetCurrentViewportIntSize(World);
	if (Size.X <= 0 || Size.Y <= 0)
	{
		UE_LOG(LogiOSDebuggerUI, Warning, TEXT("[iOSDebugger][UITree] Viewport size unavailable."));
		return;
	}

	FMargin SafeMargin(0.0f);
	if (FSlateApplication::IsInitialized())
	{
		FDisplayMetrics Metrics;
		FSlateApplication::Get().GetCachedDisplayMetrics(Metrics);
		SafeMargin = FMargin(
			Metrics.TitleSafePaddingSize.X,
			Metrics.TitleSafePaddingSize.Y,
			Metrics.TitleSafePaddingSize.Z,
			Metrics.TitleSafePaddingSize.W);
	}

	FVector2D ViewportOrigin(0.0f, 0.0f);
	if (World && World->GetGameViewport())
	{
		if (TSharedPtr<SWidget> VPWidget = World->GetGameViewport()->GetGameViewportWidget())
		{
			ViewportOrigin = VPWidget->GetCachedGeometry().GetAbsolutePosition();
		}
	}

	const bool bPortrait = (Size.Y >= Size.X);
	const float CreasePos = bPortrait ? (Size.Y * 0.5f) : (Size.X * 0.5f);
	const float CreaseHalfBand = 12.0f;

	int32 RootCount = 0;
	int32 LoggedWidgets = 0;
	for (TObjectIterator<UUserWidget> It; It && RootCount < 12 && LoggedWidgets < 40; ++It)
	{
		UUserWidget* RootWidget = *It;
		if (!IsValid(RootWidget) || RootWidget->HasAnyFlags(RF_ClassDefaultObject))
		{
			continue;
		}
		if (World && RootWidget->GetWorld() != World)
		{
			continue;
		}
		if (!RootWidget->IsInViewport() || !RootWidget->IsVisible() || !RootWidget->WidgetTree)
		{
			continue;
		}

		++RootCount;
		const FString RootName = RootWidget->GetClass()->GetName();
		RootWidget->WidgetTree->ForEachWidget([&](UWidget* Child)
		{
			if (LoggedWidgets >= 40 || !IsValid(Child) || !Child->IsVisible())
			{
				return;
			}
			const FGeometry& Geo = Child->GetCachedGeometry();
			const FVector2D AbsSize = Geo.GetAbsoluteSize();
			if (AbsSize.X <= 1.0f || AbsSize.Y <= 1.0f)
			{
				return;
			}
			const FVector2D Pos = Geo.GetAbsolutePosition() - ViewportOrigin;
			TArray<FString> Flags;
			if ((SafeMargin.Left > 0.0f && Pos.X < SafeMargin.Left) ||
				(SafeMargin.Top > 0.0f && Pos.Y < SafeMargin.Top) ||
				(SafeMargin.Right > 0.0f && (Pos.X + AbsSize.X) > (Size.X - SafeMargin.Right)) ||
				(SafeMargin.Bottom > 0.0f && (Pos.Y + AbsSize.Y) > (Size.Y - SafeMargin.Bottom)))
			{
				Flags.Add(TEXT("CLIP_SAFEZONE"));
			}
			const bool bFullScreen = (AbsSize.X >= Size.X * 0.8f) && (AbsSize.Y >= Size.Y * 0.8f);
			if (!bFullScreen)
			{
				const bool bCross = bPortrait
					? (Pos.Y < (CreasePos - CreaseHalfBand) && (Pos.Y + AbsSize.Y) > (CreasePos + CreaseHalfBand))
					: (Pos.X < (CreasePos - CreaseHalfBand) && (Pos.X + AbsSize.X) > (CreasePos + CreaseHalfBand));
				if (bCross)
				{
					Flags.Add(TEXT("CROSS_CREASE"));
				}
			}
			const FString FlagStr = Flags.Num() > 0 ? FString::Join(Flags, TEXT("|")) : TEXT("OK");
			UE_LOG(LogiOSDebuggerUI, Log, TEXT("[iOSDebugger][UITree] Root=%s Widget=%s Class=%s Pos=(%.0f,%.0f) Size=(%.0f,%.0f) Flags=[%s]"),
				*RootName,
				*Child->GetName(),
				*Child->GetClass()->GetName(),
				Pos.X,
				Pos.Y,
				AbsSize.X,
				AbsSize.Y,
				*FlagStr);
			++LoggedWidgets;
		});
	}
}

void UiOSDebuggerSubsystem::OnViewportResized(FViewport* Viewport, uint32 Unused)
{
	if (CVarIOSDbgLogUI.GetValueOnGameThread() == 0)
	{
		return;
	}

	const FIntPoint Size = Viewport ? Viewport->GetSizeXY() : iOSDebuggerInternal::GetCurrentViewportIntSize(GetWorld());
	const FString Posture = GetPostureName();
	if (Size == LastLoggedSize && Posture == LastLoggedPosture)
	{
		return;
	}

	LastLoggedSize = Size;
	LastLoggedPosture = Posture;
	DumpUIState(TEXT("ViewportResized"));
}

void UiOSDebuggerSubsystem::RegisterConsoleCommands()
{
	IConsoleManager& CM = IConsoleManager::Get();

	ConsoleCommands.Add(CM.RegisterConsoleCommand(
		TEXT("iOSDbg.DumpUI"),
		TEXT("Dump current Viewport, DPI Scale, SafeZone, Posture, and visible UMG widgets to log."),
		FConsoleCommandDelegate::CreateWeakLambda(this, [this]()
		{
			DumpUIState(TEXT("Console"));
		}),
		ECVF_Default));

	ConsoleCommands.Add(CM.RegisterConsoleCommand(
		TEXT("iOSDbg.DumpTree"),
		TEXT("Walk visible UMG widget tree and log screen bounds + CLIP_SAFEZONE/CROSS_CREASE flags."),
		FConsoleCommandDelegate::CreateWeakLambda(this, [this]()
		{
			DumpWidgetTree();
		}),
		ECVF_Default));

	ConsoleCommands.Add(CM.RegisterConsoleCommand(
		TEXT("iOSDbg.SafeZone"),
		TEXT("Set SafeZone debug overlay mode: iOSDbg.SafeZone <0|1|2>"),
		FConsoleCommandWithArgsDelegate::CreateWeakLambda(this, [this](const TArray<FString>& Args)
		{
			const int32 Mode = Args.Num() > 0 ? FCString::Atoi(*Args[0]) : 1;
			if (GEngine)
			{
				GEngine->Exec(GetWorld(), *FString::Printf(TEXT("r.DebugSafeZone.Mode %d"), FMath::Clamp(Mode, 0, 2)));
			}
			DumpUIState(FString::Printf(TEXT("SafeZone_%d"), Mode));
		}),
		ECVF_Default));

	ConsoleCommands.Add(CM.RegisterConsoleCommand(
		TEXT("iOSDbg.SetRes"),
		TEXT("Resize PIE window to iOS device preset: iOSDbg.SetRes <preset> [scale=0.5]. Presets: duo_cover_p/l, duo_open_p/l, iphone16pm_p/l, iphone16p_p/l, iphonex_p/l, ipadair_p/l"),
		FConsoleCommandWithArgsDelegate::CreateWeakLambda(this, [this](const TArray<FString>& Args)
		{
			if (Args.Num() == 0)
			{
				UE_LOG(LogiOSDebuggerUI, Log, TEXT("[iOSDebugger][UI] Usage: iOSDbg.SetRes <duo_cover_p|duo_cover_l|duo_open_p|duo_open_l|iphone16pm_p|iphone16pm_l|iphone16p_p|iphone16p_l|iphonex_p|iphonex_l|ipadair_p|ipadair_l> [scale=0.5]"));
				return;
			}
			const FString Target = Args[0].ToLower();
			const float Scale = Args.Num() > 1 ? FMath::Clamp(FCString::Atof(*Args[1]), 0.25f, 1.0f) : 0.5f;
			for (const iOSDebuggerInternal::FResPreset& P : iOSDebuggerInternal::GPresets)
			{
				if (Target == P.Name)
				{
					const int32 W = FMath::Max(200, FMath::RoundToInt(P.Width * Scale));
					const int32 H = FMath::Max(200, FMath::RoundToInt(P.Height * Scale));
					if (GEngine)
					{
						GEngine->Exec(GetWorld(), *FString::Printf(TEXT("r.SetRes %dx%dw"), W, H));
					}
					UE_LOG(LogiOSDebuggerUI, Log, TEXT("[iOSDebugger][UI] Applied preset=%s scale=%.2f -> %dx%d"), P.Name, Scale, W, H);
					return;
				}
			}
			UE_LOG(LogiOSDebuggerUI, Warning, TEXT("[iOSDebugger][UI] Unknown preset: %s"), *Target);
		}),
		ECVF_Default));
}

void UiOSDebuggerSubsystem::UnregisterConsoleCommands()
{
	IConsoleManager& CM = IConsoleManager::Get();
	for (IConsoleObject* Cmd : ConsoleCommands)
	{
		if (Cmd)
		{
			CM.UnregisterConsoleObject(Cmd, false);
		}
	}
	ConsoleCommands.Empty();
}

void UiOSDebuggerSubsystem::RegisterHingeObserver()
{
#if PLATFORM_IOS && !PLATFORM_TVOS && !PLATFORM_VISIONOS
	TWeakObjectPtr<UiOSDebuggerSubsystem> WeakThis(this);
	dispatch_async(dispatch_get_main_queue(), ^{
#if defined(__IPHONE_27_1)
		if (@available(iOS 27.1, *))
		{
			IOSAppDelegate* AppDelegate = [IOSAppDelegate GetDelegate];
			UIView* TargetView = (UIView*)AppDelegate.IOSView;
			if (TargetView == nil && AppDelegate.Window != nil)
			{
				TargetView = AppDelegate.Window.rootViewController.view;
			}
			if (TargetView == nil)
			{
				return;
			}

			if (iOSDebuggerInternal::ActiveInteraction != nil && iOSDebuggerInternal::ActiveTargetView != nil)
			{
				[iOSDebuggerInternal::ActiveTargetView removeInteraction:iOSDebuggerInternal::ActiveInteraction];
#if !__has_feature(objc_arc)
				[iOSDebuggerInternal::ActiveInteraction release];
				[iOSDebuggerInternal::ActiveTargetView release];
#endif
				iOSDebuggerInternal::ActiveInteraction = nil;
				iOSDebuggerInternal::ActiveTargetView = nil;
			}

			UIHingeInteraction* Interaction = [[UIHingeInteraction alloc] initWithUpdateHandler:^(UIHingeInteraction* UnusedInteraction, UIHingeInteractionUpdate* Update) {
				if (Update != nil && Update.hinge != nil)
				{
					iOSDebuggerInternal::HingeStatus.store(static_cast<int32>(Update.hinge.status), std::memory_order_relaxed);
					iOSDebuggerInternal::HingeAngleRad.store(static_cast<float>(Update.hinge.angle), std::memory_order_relaxed);
				}
				else
				{
					iOSDebuggerInternal::HingeStatus.store(0, std::memory_order_relaxed);
					iOSDebuggerInternal::HingeAngleRad.store(-1.0f, std::memory_order_relaxed);
				}

				AsyncTask(ENamedThreads::GameThread, [WeakThis]()
				{
					if (UiOSDebuggerSubsystem* StrongThis = WeakThis.Get())
					{
						if (CVarIOSDbgLogUI.GetValueOnGameThread() != 0)
						{
							const FString Posture = StrongThis->GetPostureName();
							if (Posture != StrongThis->LastLoggedPosture)
							{
								StrongThis->LastLoggedPosture = Posture;
								StrongThis->DumpUIState(TEXT("HingeChanged"));
							}
						}
					}
				});
			}];

			[TargetView addInteraction:Interaction];
			iOSDebuggerInternal::ActiveInteraction = Interaction;
			iOSDebuggerInternal::ActiveTargetView = TargetView;
#if !__has_feature(objc_arc)
			[iOSDebuggerInternal::ActiveTargetView retain];
#endif
		}
#endif
	});
#endif
}

void UiOSDebuggerSubsystem::UnregisterHingeObserver()
{
#if PLATFORM_IOS && !PLATFORM_TVOS && !PLATFORM_VISIONOS
	dispatch_async(dispatch_get_main_queue(), ^{
#if defined(__IPHONE_27_1)
		if (@available(iOS 27.1, *))
		{
			if (iOSDebuggerInternal::ActiveInteraction != nil && iOSDebuggerInternal::ActiveTargetView != nil)
			{
				[iOSDebuggerInternal::ActiveTargetView removeInteraction:iOSDebuggerInternal::ActiveInteraction];
#if !__has_feature(objc_arc)
				[iOSDebuggerInternal::ActiveInteraction release];
				[iOSDebuggerInternal::ActiveTargetView release];
#endif
			}
			iOSDebuggerInternal::ActiveInteraction = nil;
			iOSDebuggerInternal::ActiveTargetView = nil;
		}
#endif
	});
#endif
}
