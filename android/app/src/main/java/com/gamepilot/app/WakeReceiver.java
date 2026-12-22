package com.gamepilot.app;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;

/** 仅接收系统、自己的闹钟及本机引擎的刷新信号。用户手动停机后不自动重启。 */
public class WakeReceiver extends BroadcastReceiver {
    @Override
    public void onReceive(Context context, Intent intent) {
        if (!EngineService.wanted(context)) {
            EngineService.scheduleAlarm(context, 0);
            return;
        }
        try {
            EngineService.launch(context, intent.getAction() == null);
        } catch (IllegalStateException backgroundRestricted) {
            EngineService.recoverAlarm(context);
        }
    }
}
