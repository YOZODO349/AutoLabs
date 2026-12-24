package com.gamepilot.app;

import java.util.regex.Pattern;
import org.junit.Test;
import static org.junit.Assert.*;

public class EngineInstallTest {
    @Test public void legacyStopDoesNotMatchInstaller() {
        // 0.1.13 及更早版本在升级中仍会调用旧 gp.sh，按正则查找整条命令。
        Pattern legacy = Pattern.compile("gamepilot.mobile");
        assertTrue(legacy.matcher("python3 -m gamepilot.mobile").find());
        assertTrue(legacy.matcher("src/gamepilot/mobile.py").find());
        String command = Engine.installScript("/data/app/com.gamepilot.app/base.apk",
                "{\"version_code\":17}", "17-123456789");
        assertFalse(legacy.matcher("sh -c " + command).find());
        assertTrue(command.contains("sh $G/gp.sh stop"));
        assertTrue(command.contains("mobile.py"));
        assertTrue(command.contains("device.yaml"));
    }
}
