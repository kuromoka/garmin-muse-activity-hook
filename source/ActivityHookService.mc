import Toybox.Activity;
import Toybox.Application.Properties;
import Toybox.Background;
import Toybox.Communications;
import Toybox.Lang;
import Toybox.System;

(:background)
class ActivityHookService extends System.ServiceDelegate {
    function initialize() {
        ServiceDelegate.initialize();
    }

    function onActivityCompleted(activity as {:sport as Activity.Sport, :subSport as Activity.SubSport}) as Void {
        var webhookUrl = Properties.getValue("webhookUrl");
        if (!(webhookUrl instanceof String) || webhookUrl.length() == 0) {
            Background.exit("No URL");
            return;
        }
        var url = webhookUrl;
        var token = Properties.getValue("apiToken");
        if (token instanceof String && token.length() > 0) {
            var sep = url.find("?") != null ? "&" : "?";
            url = url + sep + "token=" + token;
        }

        var sportVal = activity[:sport];
        var subSportVal = activity[:subSport];
        var body = {
            "event" => "activity_completed",
            "sport" => sportVal != null ? sportVal.toNumber() : -1,
            "sub_sport" => subSportVal != null ? subSportVal.toNumber() : -1,
        } as Dictionary<Object, Object>;

        var options = {
            :method => Communications.HTTP_REQUEST_METHOD_POST,
            :headers => {
                "Content-Type" => Communications.REQUEST_CONTENT_TYPE_JSON,
            },
            :responseType => Communications.HTTP_RESPONSE_CONTENT_TYPE_JSON,
        };

        Communications.makeWebRequest(url, body, options, method(:onReceive));
    }

    function onReceive(responseCode as Number, data as Dictionary or String or Null) as Void {
        if (responseCode >= 200 && responseCode < 300) {
            Background.exit("Sent HTTP " + responseCode.toString());
        } else {
            Background.exit("Err HTTP " + responseCode.toString());
        }
    }
}
