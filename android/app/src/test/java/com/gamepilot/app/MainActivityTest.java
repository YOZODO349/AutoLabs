package com.gamepilot.app;

import android.Manifest;
import android.graphics.Color;
import android.os.Build;
import android.view.View;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.widget.Button;
import android.widget.FrameLayout;
import android.widget.TextView;

import org.junit.Test;
import org.junit.runner.RunWith;
import org.robolectric.Robolectric;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.RuntimeEnvironment;
import org.robolectric.Shadows;
import org.robolectric.annotation.Config;
import org.robolectric.annotation.Implementation;
import org.robolectric.annotation.Implements;
import org.robolectric.annotation.LooperMode;
import org.robolectric.shadows.ShadowWebView;
import org.robolectric.util.ReflectionHelpers;

import static org.junit.Assert.*;

@RunWith(RobolectricTestRunner.class)
@Config(sdk = {30, 31, 32, 33, 34, 35}, qualifiers = "sw800dp-w800dp-h1280dp-port-night")
@LooperMode(LooperMode.Mode.PAUSED)
public class MainActivityTest {
    @Test public void updateNeedsThePermissionAndShizukuMetadata() throws Exception {
        android.content.Context ctx = RuntimeEnvironment.getApplication();
        var info = ctx.getPackageManager().getPackageInfo(ctx.getPackageName(),
                android.content.pm.PackageManager.GET_META_DATA
                | android.content.pm.PackageManager.GET_PERMISSIONS
                | android.content.pm.PackageManager.GET_PROVIDERS);
        assertTrue(AppUpdater.supportsShizuku(info));
        info.applicationInfo.metaData = new android.os.Bundle(info.applicationInfo.metaData);
        info.applicationInfo.metaData.remove("moe.shizuku.client.V3_SUPPORT");
        assertFalse(AppUpdater.supportsShizuku(info));
        info.applicationInfo.metaData.putBoolean("moe.shizuku.client.V3_SUPPORT", true);
        info.requestedPermissions = new String[0];
        assertFalse(AppUpdater.supportsShizuku(info));
    }

    @Test public void coldStartDoesNotNeedDecorOrWebView() {
        var activity = Robolectric.buildActivity(MainActivity.class);
        MainActivity app = activity.get();
        // getDecorView() 本身会创建窗口，必须用 peek 才能测到原来的崩溃。
        assertNull(app.getWindow().peekDecorView());
        activity.create();
        assertNull(ReflectionHelpers.getField(app, "web"));
        var request = Shadows.shadowOf(app).getLastRequestedPermission();
        if (Build.VERSION.SDK_INT < 33) {
            assertNull(request);
        } else {
            assertNotNull(request);
            assertArrayEquals(new String[]{Manifest.permission.POST_NOTIFICATIONS}, request.requestedPermissions);
        }

        var color = ReflectionHelpers.ClassParameter.from(int.class, Color.WHITE);
        // 已经放进 DecorView 的子视图可能拿到临时控制器，用独立视图模拟控制器不可用。
        FrameLayout root = ReflectionHelpers.getField(app, "root");
        FrameLayout detached = new FrameLayout(app);
        assertNull(detached.getWindowInsetsController());
        ReflectionHelpers.setField(app, "root", detached);
        ReflectionHelpers.callInstanceMethod(app, "applyFrameColor", color);
        assertNull(ReflectionHelpers.getField(app, "frameColor"));
        ReflectionHelpers.setField(app, "root", root);
        activity.start().postCreate(null).resume().visible();
        ReflectionHelpers.callInstanceMethod(app, "applyFrameColor", color);
        assertEquals(Integer.valueOf(Color.WHITE), ReflectionHelpers.<Integer>getField(app, "frameColor"));
        activity.pause().stop().destroy();
    }

    @Test @Config(sdk = {33, 34, 35})
    public void alreadyGrantedNotificationsAreNotRequestedAgain() {
        Shadows.shadowOf(RuntimeEnvironment.getApplication()).grantPermissions(Manifest.permission.POST_NOTIFICATIONS);
        var activity = Robolectric.buildActivity(MainActivity.class).create();
        assertNull(Shadows.shadowOf(activity.get()).getLastRequestedPermission());
        activity.destroy();
    }

    @Implements(WebView.class)
    public static class BrokenFirstWebView extends ShadowWebView {
        static int attempts;

        @Implementation @Override protected WebSettings getSettings() {
            if (++attempts == 1) throw new IllegalStateException("WebView initialization failed");
            return super.getSettings();
        }
    }

    @Test @Config(shadows = BrokenFirstWebView.class)
    public void brokenWebViewKeepsSetupAndWaitsForRetry() {
        BrokenFirstWebView.attempts = 0;
        var activity = Robolectric.buildActivity(MainActivity.class).create();
        MainActivity app = activity.get();
        assertEquals(0, BrokenFirstWebView.attempts);
        ReflectionHelpers.callInstanceMethod(app, "showPanel");
        View setup = ReflectionHelpers.getField(app, "setup");
        TextView state = ReflectionHelpers.getField(app, "state");
        Button retry = ReflectionHelpers.getField(app, "retryPanel");
        assertEquals(View.VISIBLE, setup.getVisibility());
        assertTrue(state.getText().toString().contains("WebView"));
        assertEquals(View.VISIBLE, retry.getVisibility());
        assertNull(ReflectionHelpers.getField(app, "web"));
        ReflectionHelpers.callInstanceMethod(app, "refresh");
        ReflectionHelpers.callInstanceMethod(app, "showPanel");
        assertEquals(1, BrokenFirstWebView.attempts);

        retry.performClick();
        WebView panel = ReflectionHelpers.getField(app, "web");
        assertNotNull(panel);
        assertEquals(View.GONE, setup.getVisibility());
        var shadow = Shadows.shadowOf(panel);
        assertEquals(Engine.PANEL, shadow.getLastLoadedUrl());
        assertNotNull(shadow.getJavascriptInterface("AutoLabAndroid"));
        assertNotNull(shadow.getJavascriptInterface("YOAutoAndroid"));
        var oldClient = shadow.getWebViewClient();
        assertTrue(oldClient.onRenderProcessGone(panel, null));
        assertTrue(shadow.wasDestroyCalled());
        assertNull(panel.getParent());
        assertEquals(View.VISIBLE, retry.getVisibility());
        retry.performClick();
        WebView replacement = ReflectionHelpers.getField(app, "web");
        assertNotNull(replacement);
        assertNotSame(panel, replacement);
        assertTrue(oldClient.onRenderProcessGone(panel, null));
        assertSame(replacement, ReflectionHelpers.getField(app, "web"));
        activity.destroy();
        assertTrue(Shadows.shadowOf(replacement).wasDestroyCalled());
    }
}
