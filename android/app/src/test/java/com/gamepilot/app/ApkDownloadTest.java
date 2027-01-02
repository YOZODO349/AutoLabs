package com.gamepilot.app;

import com.sun.net.httpserver.HttpExchange;
import com.sun.net.httpserver.HttpServer;

import org.junit.After;
import org.junit.Before;
import org.junit.Rule;
import org.junit.Test;
import org.junit.rules.TemporaryFolder;

import java.io.File;
import java.io.IOException;
import java.net.InetSocketAddress;
import java.nio.file.Files;
import java.security.MessageDigest;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;
import java.util.Random;
import java.util.concurrent.CopyOnWriteArrayList;

import static org.junit.Assert.*;

public class ApkDownloadTest implements ApkDownload.Listener {
    @Rule public TemporaryFolder cache = new TemporaryFolder();
    private final byte[] data = new byte[512 * 1024 + 21];
    private static final int BREAK = 208153;
    private HttpServer server;
    private String url, sha;
    private File partial;
    private ApkDownload download;
    private final List<String> requests = new CopyOnWriteArrayList<>();
    private final List<Long> retries = new ArrayList<>();
    private boolean verified, cancel;

    @Before public void setup() throws Exception {
        new Random(19).nextBytes(data);
        StringBuilder hex = new StringBuilder();
        for (byte b : MessageDigest.getInstance("SHA-256").digest(data)) hex.append(String.format("%02x", b));
        sha = hex.toString();
        partial = new File(cache.getRoot(), sha + ".part");
        download = new ApkDownload("AutoLabs/test", this, 0);
        server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        url = "http://127.0.0.1:" + server.getAddress().getPort();
        server.createContext("/", this::respond);
        server.start();
    }

    @After public void close() { server.stop(0); }
    @Override public void progress(long got, long total) {
        if (cancel && got > 0) download.cancel();
    }
    @Override public void retry(int attempt, long bytes, IOException cause) { retries.add(bytes); }
    @Override public void verifying() { verified = true; }

    private void respond(HttpExchange x) throws IOException {
        try {
            String path = x.getRequestURI().getPath();
            String range = x.getRequestHeaders().getFirst("Range");
            requests.add(path + " " + range);
            if (path.equals("/release")) {
                x.getResponseHeaders().set("Location", "/asset" + requests.size());
                x.sendResponseHeaders(302, -1);
                return;
            }
            if (path.equals("/busy") || path.equals("/missing") || (range != null && path.equals("/expired"))) {
                x.sendResponseHeaders(path.equals("/busy") ? 503 : path.equals("/missing") ? 404 : 416, -1);
                return;
            }
            int start = 0;
            if (range != null && !path.equals("/ignore")) {
                start = path.equals("/wrong") ? 1 : Integer.parseInt(range.substring(6, range.length() - 1));
                x.getResponseHeaders().set("Content-Range", "bytes " + start + "-" + (data.length - 1) + "/" + data.length);
            }
            x.sendResponseHeaders(start == 0 ? 200 : 206, data.length - start);
            x.getResponseBody().write(data, start, path.equals("/asset1") ? BREAK : data.length - start);
        } finally {
            x.close();
        }
    }

    private void seed() throws IOException {
        Files.write(partial.toPath(), Arrays.copyOf(data, BREAK));
    }

    private void complete(String path) throws Exception {
        File result = download.fetch(url + path, sha, cache.getRoot());
        assertTrue(verified);
        assertArrayEquals(data, Files.readAllBytes(result.toPath()));
    }

    @Test(timeout=10000) public void socketClosesMidBodyThenRangeSurvivesFreshRedirect() throws Exception {
        complete("/release");
        assertEquals(Arrays.asList((long) BREAK), retries);
        assertEquals(Arrays.asList("/release null", "/asset1 null", "/release bytes=" + BREAK + "-",
                "/asset3 bytes=" + BREAK + "-"), requests);
    }

    @Test public void failedAttemptsPreservePartialForNextClick() throws Exception {
        seed();
        assertThrows(IOException.class, () -> download.fetch(url + "/busy", sha, cache.getRoot()));
        assertEquals(ApkDownload.RETRIES + 1, requests.size());
        assertEquals(BREAK, partial.length());
        assertFalse(verified);
        download = new ApkDownload("AutoLabs/test", this, 0);
        complete("/ok");
        assertEquals("/ok bytes=" + BREAK + "-", requests.get(requests.size() - 1));
    }

    @Test public void ignoresRangeWithoutDuplicatingPrefix() throws Exception {
        seed();
        complete("/ignore");
        assertEquals(1, requests.size());
    }

    @Test public void wrongRangeNeverAppended() throws Exception {
        seed();
        complete("/wrong");
        assertEquals(Arrays.asList("/wrong bytes=" + BREAK + "-", "/wrong null"), requests);
    }

    @Test public void rejectedRangeRestarts() throws Exception {
        seed();
        complete("/expired");
        assertEquals("/expired null", requests.get(1));
    }

    @Test public void badPrefixFailsWholeFileHashAndIsDiscarded() throws Exception {
        Files.write(partial.toPath(), new byte[BREAK]);
        assertThrows(IllegalStateException.class, () -> download.fetch(url + "/ok", sha, cache.getRoot()));
        assertTrue(verified);
        assertFalse(partial.exists());
    }

    @Test public void differentReleaseStartsClean() throws Exception {
        File other = new File(cache.getRoot(), "a".repeat(64) + ".part");
        Files.write(other.toPath(), new byte[BREAK]);
        complete("/ok");
        assertEquals("/ok null", requests.get(0));
        assertFalse(other.exists());
    }

    @Test public void explicitCancelDoesNotRetryOrVerify() throws Exception {
        cancel = true;
        try {
            download.fetch(url + "/ok", sha, cache.getRoot());
            fail();
        } catch (InterruptedException | IOException expected) {
            assertTrue(retries.isEmpty());
            assertFalse(verified);
            assertFalse(partial.exists());
        }
    }

    @Test public void permanentErrorIsNotRetried() {
        assertThrows(IllegalStateException.class, () -> download.fetch(url + "/missing", sha, cache.getRoot()));
        assertTrue(retries.isEmpty());
    }

    @Test public void rejectUntrustedHttp() {
        assertFalse(ApkDownload.allowedUrl("http://127.0.0.1:80@example.com/apk"));
        assertFalse(ApkDownload.allowedUrl("http://github.com/a.apk"));
        assertTrue(ApkDownload.allowedUrl("https://github.com/a.apk"));
    }
}
