package com.gamepilot.app;

import java.io.EOFException;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

import javax.net.ssl.SSLHandshakeException;
import javax.net.ssl.SSLPeerUnverifiedException;

/** The expected digest identifies a partial file even when the asset URL expires. */
final class ApkDownload {
    static final int RETRIES = 4;
    private static final Pattern RANGE = Pattern.compile("bytes (\\d+)-(\\d+)/(\\d+)", Pattern.CASE_INSENSITIVE);

    interface Listener {
        void progress(long bytes, long total);
        void retry(int attempt, long bytes, IOException cause);
        void verifying();
    }

    private final String agent;
    private final Listener listener;
    private final long delayMs;
    private volatile HttpURLConnection active;
    private volatile boolean cancelled;

    ApkDownload(String agent, Listener listener, long delayMs) {
        this.agent = agent;
        this.listener = listener;
        this.delayMs = delayMs;
    }

    static boolean allowedUrl(String raw) {
        if (raw == null) return false;
        try {
            URL url = new URL(raw.trim());
            String host = url.getHost();
            if (url.getUserInfo() != null || host.isEmpty()) return false;
            return "https".equals(url.getProtocol()) || ("http".equals(url.getProtocol())
                    && url.getPort() > 0 && ("127.0.0.1".equals(host) || "localhost".equals(host)));
        } catch (IOException invalid) {
            return false;
        }
    }

    void cancel() {
        cancelled = true;
        HttpURLConnection conn = active;
        // Android may block in disconnect(). Never do that on the WebView bridge thread.
        if (conn != null) new Thread(conn::disconnect, "apk-disconnect").start();
    }

    private void checkCancelled() throws InterruptedException {
        if (cancelled || Thread.currentThread().isInterrupted()) throw new InterruptedException();
    }

    File fetch(String url, String sha, File dir) throws IOException, InterruptedException {
        if (!sha.matches("[0-9a-f]{64}") || !allowedUrl(url)) throw new IllegalArgumentException("更新信息无效");
        if (!dir.isDirectory() && !dir.mkdirs()) throw new IOException("无法创建更新缓存");
        File part = new File(dir, sha + ".part");
        File[] old = dir.listFiles();
        if (old != null) for (File file : old) {
            if (!file.equals(part) && file.getName().matches("(?:[0-9a-f]{64}|update\\.apk)\\.part")) file.delete();
        }
        try {
            for (int attempt = 0; ; attempt++) {
                checkCancelled();
                try {
                    // Always start at the release URL, never a cached, expiring CDN redirect.
                    transfer(url, part);
                    break;
                } catch (IOException e) {
                    checkCancelled();
                    if (attempt == RETRIES || e instanceof SSLPeerUnverifiedException
                            || (e instanceof SSLHandshakeException && e.getCause() instanceof java.security.cert.CertificateException)
                            || e instanceof java.io.FileNotFoundException) throw e;
                    listener.retry(attempt + 1, part.length(), e);
                    Thread.sleep(delayMs << attempt);
                }
            }
            checkCancelled();
            listener.verifying();
            if (!sha.equals(digest(part))) {
                part.delete();
                throw new IllegalStateException("安装包校验失败（SHA-256 不一致），请重新下载");
            }
            checkCancelled();
            return part;
        } finally {
            if (cancelled) part.delete();
        }
    }

    private void transfer(String start, File part) throws IOException, InterruptedException {
        long offset = part.length();
        URL url = new URL(start);
        for (int hop = 0; hop < 6; hop++) {
            checkCancelled();
            if (!allowedUrl(url.toString())) throw new SecurityException("下载地址不安全");
            HttpURLConnection c = (HttpURLConnection) url.openConnection();
            active = c;
            try {
                checkCancelled();
                c.setInstanceFollowRedirects(false);
                c.setUseCaches(false);
                c.setConnectTimeout(15_000);
                c.setReadTimeout(30_000);
                c.setRequestProperty("User-Agent", agent);
                c.setRequestProperty("Accept-Encoding", "identity");
                if (offset > 0) c.setRequestProperty("Range", "bytes=" + offset + "-");
                int code = c.getResponseCode();
                if (code == 301 || code == 302 || code == 303 || code == 307 || code == 308) {
                    String location = c.getHeaderField("Location");
                    if (location == null || location.isEmpty()) throw new IllegalStateException("重定向地址为空");
                    URL next = new URL(url, location);
                    if ("https".equals(url.getProtocol()) && !"https".equals(next.getProtocol()))
                        throw new SecurityException("更新地址不能降级为 HTTP");
                    url = next;
                    continue;
                }
                long total = c.getContentLengthLong();
                if (code == 206) {
                    long full = rangeSize(c.getHeaderField("Content-Range"), offset, total);
                    if (full < 0) {
                        part.delete();
                        throw new IOException("续传位置不匹配");
                    }
                    total = full;
                } else if (code == 200) {
                    // The server ignored Range. Truncate instead of appending a second APK.
                    offset = 0;
                } else if (code == 416 && offset > 0) {
                    part.delete();
                    throw new IOException("服务器要求重新下载");
                } else if (code == 408 || code == 429 || code >= 500 || code == -1) {
                    throw new IOException("HTTP " + code);
                } else {
                    throw new IllegalStateException("服务器返回 HTTP " + code);
                }
                copy(c, part, offset, total);
                return;
            } finally {
                active = null;
                c.disconnect();
            }
        }
        throw new IllegalStateException("下载重定向次数过多");
    }

    private static long rangeSize(String raw, long offset, long length) {
        Matcher m = RANGE.matcher(raw == null ? "" : raw.trim());
        if (!m.matches()) return -1;
        try {
            long start = Long.parseLong(m.group(1)), end = Long.parseLong(m.group(2)), size = Long.parseLong(m.group(3));
            return start == offset && end >= start && end < size
                    && (length < 0 || length == end - start + 1) ? size : -1;
        } catch (NumberFormatException invalid) {
            return -1;
        }
    }

    private void copy(HttpURLConnection c, File part, long got, long total) throws IOException, InterruptedException {
        byte[] buf = new byte[64 * 1024];
        try (InputStream in = c.getInputStream(); FileOutputStream out = new FileOutputStream(part, got > 0)) {
            listener.progress(got, total);
            int n;
            while ((n = in.read(buf)) != -1) {
                checkCancelled();
                out.write(buf, 0, n);
                got += n;
                listener.progress(got, total);
            }
            if (total >= 0 && got != total) throw new EOFException("安装包下载不完整");
            out.getFD().sync();
        }
    }

    private String digest(File part) throws IOException, InterruptedException {
        MessageDigest md;
        try {
            md = MessageDigest.getInstance("SHA-256");
        } catch (NoSuchAlgorithmException unavailable) {
            throw new AssertionError(unavailable);
        }
        byte[] buf = new byte[64 * 1024];
        try (InputStream in = new FileInputStream(part)) {
            int n;
            while ((n = in.read(buf)) != -1) {
                checkCancelled();
                md.update(buf, 0, n);
            }
        }
        StringBuilder hex = new StringBuilder(64);
        for (byte b : md.digest()) {
            hex.append(Character.forDigit((b & 255) >>> 4, 16)).append(Character.forDigit(b & 15, 16));
        }
        return hex.toString();
    }
}
