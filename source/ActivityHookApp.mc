import Toybox.Application;
import Toybox.Application.Storage;
import Toybox.Background;
import Toybox.Lang;
import Toybox.System;
import Toybox.WatchUi;

(:background)
class ActivityHookApp extends Application.AppBase {
    function initialize() {
        AppBase.initialize();
    }

    function onStart(state as Dictionary?) as Void {
        registerHook();
    }

    function onStop(state as Dictionary?) as Void {
    }

    (:typecheck(disableBackgroundCheck))
    function getInitialView() as [Views] or [Views, InputDelegates] {
        return [new ActivityHookView()];
    }

    function getServiceDelegate() as [System.ServiceDelegate] {
        return [new ActivityHookService()];
    }

    function onBackgroundData(data as Application.PersistableType) as Void {
        if (data instanceof String) {
            Storage.setValue("lastResult", data);
            WatchUi.requestUpdate();
        }
    }

    function onSettingsChanged() as Void {
        registerHook();
    }

    private function registerHook() as Void {
        if (Toybox.System has :ServiceDelegate && Toybox.Background has :registerForActivityCompletedEvent) {
            Background.registerForActivityCompletedEvent();
        }
    }
}
