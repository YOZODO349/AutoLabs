package com.gamepilot.app;

import android.app.Activity;

import com.sun.net.httpserver.HttpServer;

import org.json.JSONObject;
import org.junit.Test;
import org.junit.runner.RunWith;
import org.robolectric.Robolectric;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.annotation.Config;

import java.io.ByteArrayOutputStream;
import java.net.InetSocketAddress;
import java.nio.file.Files;
import java.security.MessageDigest;
import java.util.Arrays;
import java.util.List;
import java.util.Random;
import java.util.concurrent.CopyOnWriteArrayList;
import java.util.zip.ZipEntry;
import java.util.zip.ZipOutputStream;

import static org.junit.Assert.*;

@RunWith(RobolectricTestRunner.class)
@Config(sdk = 35)
public class ApkDownloadBridgeTest {
    @Test public void interruptedBridgeDownloadIsReadyOnlyAfterWholeFileVerification() throws Exception {
        var activity = Robolectric.buildActivity(Activity.class).create();
        Activity app = activity.get();
        app.finish(); // Keep the installer out of this test.
        AppUpdater.Bridge bridge = new AppUpdater(app).bridge();
        ByteArrayOutputStream buffer = new ByteArrayOutputStream();
        try (ZipOutputStream zip = new ZipOutputStream(buffer)) {
            zip.putNextEntry(new ZipEntry("assets/engine-abi.txt"));
            zip.write(AppUpdater.primaryAbi().getBytes("UTF-8"));
            zip.putNextEntry(new ZipEntry("assets/runtime.tar"));
            byte[] payload = new byte[256 * 1024];
            new Random(37).nextBytes(payload);
            zip.write(payload);
        }
        byte[] apk = buffer.toByteArray();
        int cut = apk.length / 2;
        StringBuilder sha = new StringBuilder();
        for (byte b : MessageDigest.getInstance("SHA-256").digest(apk)) sha.append(String.format("%02x", b));
        HttpServer server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        List<String> ranges = new CopyOnWriteArrayList<>();
        server.createContext("/", x -> {
            try {
                ranges.add(String.valueOf(x.getRequestHeaders().getFirst("Range")));
                if (ranges.size() == 1) {
                    x.sendResponseHeaders(200, apk.length);
                    x.getResponseBody().write(apk, 0, cut);
                } else {
                    x.getResponseHeaders().set("Content-Range", "bytes " + cut + "-" + (apk.length - 1) + "/" + apk.length);
                    x.sendResponseHeaders(206, apk.length - cut);
                    x.getResponseBody().write(apk, cut, apk.length - cut);
                }
            } finally {
                x.close();
            }
        });
        server.start();
        try {
            bridge.startDownload("http://127.0.0.1:" + server.getAddress().getPort() + "/update.apk", sha.toString(), "2.0");
            JSONObject status = new JSONObject(bridge.getDownloadState());
            long deadline = System.nanoTime() + 10_000_000_000L;
            while (!"ready".equals(status.getString("state")) && !"error".equals(status.getString("state"))
                    && System.nanoTime() < deadline) {
                Thread.sleep(30);
                status = new JSONObject(bridge.getDownloadState());
            }
            assertEquals(status.toString(), "ready", status.getString("state"));
            assertEquals(Arrays.asList("null", "bytes=" + cut + "-"), ranges);
            assertEquals(apk.length, status.getLong("downloaded"));
            assertEquals(apk.length, status.getLong("total"));
            assertEquals("", status.getString("error"));
            assertTrue(status.getBoolean("hasFile"));
            assertArrayEquals(apk, Files.readAllBytes(ApkProvider.apkFile(app).toPath()));
        } finally {
            server.stop(0);
            activity.destroy();
        }
    }
}
