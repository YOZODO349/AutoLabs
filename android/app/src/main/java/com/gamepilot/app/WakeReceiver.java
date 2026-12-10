package com.gamepilot.app;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;

/** 开机、App 更新后、以及每 10 分钟的系统闹钟：把常驻服务叫起来（已经在跑就什么都不变）。 */
public class WakeReceiver extends BroadcastReceiver {
    @Override
    public void onReceive(Context context, Intent intent) {
        EngineService.launch(context);
        EngineService.scheduleAlarm(context);
    }
}
