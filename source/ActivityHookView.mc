import Toybox.Application.Properties;
import Toybox.Application.Storage;
import Toybox.Background;
import Toybox.Graphics;
import Toybox.Lang;
import Toybox.WatchUi;

class ActivityHookView extends WatchUi.View {
    function initialize() {
        View.initialize();
    }

    function onUpdate(dc as Dc) as Void {
        var w = dc.getWidth();
        var h = dc.getHeight();
        dc.setColor(Graphics.COLOR_BLACK, Graphics.COLOR_BLACK);
        dc.clear();

        var registered = false;
        if (Toybox.Background has :getActivityCompletedEventRegistered) {
            registered = Background.getActivityCompletedEventRegistered();
        }
        var url = Properties.getValue("webhookUrl");
        var hasUrl = (url instanceof String && url.length() > 0);
        var last = Storage.getValue("lastResult");
        var lastStr = (last instanceof String && last.length() > 0) ? last : "Waiting for activity";

        var cx = w / 2;
        dc.setColor(Graphics.COLOR_WHITE, Graphics.COLOR_TRANSPARENT);
        dc.drawText(cx, (h * 0.28).toNumber(), Graphics.FONT_SMALL, "Activity Hook", Graphics.TEXT_JUSTIFY_CENTER);

        dc.setColor(registered && hasUrl ? Graphics.COLOR_GREEN : Graphics.COLOR_YELLOW, Graphics.COLOR_TRANSPARENT);
        var stateText = !hasUrl ? "Set webhookUrl" : (registered ? "Hook OK" : "Not registered");
        dc.drawText(cx, (h * 0.46).toNumber(), Graphics.FONT_TINY, stateText, Graphics.TEXT_JUSTIFY_CENTER);

        dc.setColor(Graphics.COLOR_LT_GRAY, Graphics.COLOR_TRANSPARENT);
        dc.drawText(cx, (h * 0.64).toNumber(), Graphics.FONT_XTINY, lastStr, Graphics.TEXT_JUSTIFY_CENTER);
    }
}
