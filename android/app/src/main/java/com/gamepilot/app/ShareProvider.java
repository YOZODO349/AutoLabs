package com.gamepilot.app;

import android.app.Activity;
import android.content.ClipData;
import android.content.ContentProvider;
import android.content.ContentValues;
import android.content.Context;
import android.content.Intent;
import android.database.Cursor;
import android.database.MatrixCursor;
import android.net.Uri;
import android.os.ParcelFileDescriptor;
import android.provider.OpenableColumns;

import java.io.File;
import java.io.FileNotFoundException;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.util.regex.Pattern;

/**
 * Hands a fault zip to WeChat / QQ / any app through the system share sheet (user 2026-12-14: players can't find
 * 下载/AutoLabs/ on the phone, they only know "tap a button, pick WeChat, send").
 * The zip in Download was written by the shell-uid engine and the App can't read it there under scoped storage,
 * so it is pulled from the engine over 127.0.0.1 into cache/share/ and served read-only from here.
 * Only serves cache/share/AutoLabs-fault-*.zip (no arbitrary path access).
 */
public final class ShareProvider extends ContentProvider {
    static final String MIME_ZIP = "application/zip";
    private static final Pattern NAME = Pattern.compile("AutoLabs-fault-\\d{8}_\\d{6}\\.zip");
    private static final Pattern PATH = Pattern.compile("api/fault/file/\\d{8}_\\d{6}");

    static File dir(Context ctx) {
        return new File(ctx.getCacheDir(), "share");
    }

    /** Pull {@code path} from the engine and open the share sheet. Returns "" when the sheet opened, else why not. */
    static String shareFault(Activity activity, String path, String name) {
        String p = path == null ? "" : path.replaceFirst("^/", "");
        if (!PATH.matcher(p).matches() || name == null || !NAME.matcher(name).matches()) return "故障包地址不对";
        File d = dir(activity);
        File[] old = d.listFiles();
        if (old != null) for (File f : old) if (!f.getName().equals(name)) f.delete();
        File out = new File(d, name), tmp = new File(d, name + ".part");
        HttpURLConnection c = null;
        try {
            if (!d.isDirectory() && !d.mkdirs()) return "手机存储写不进去";
            c = (HttpURLConnection) new URL(Engine.PANEL + p).openConnection();
            c.setConnectTimeout(5000);
            c.setReadTimeout(30000);
            if (c.getResponseCode() != 200) return "故障包不见了，请重新点「报告日志」";
            try (InputStream in = c.getInputStream(); FileOutputStream fo = new FileOutputStream(tmp)) {
                byte[] buf = new byte[64 * 1024];
                for (int n; (n = in.read(buf)) > 0; ) fo.write(buf, 0, n);
            }
            if (!tmp.renameTo(out)) return "手机存储写不进去";
        } catch (Exception e) {
            tmp.delete();
            return "取故障包失败：" + e.getMessage();
        } finally {
            if (c != null) c.disconnect();
        }
        Uri uri = new Uri.Builder().scheme("content").authority(activity.getPackageName() + ".shareprovider")
                .path("/" + name).build();
        Intent send = new Intent(Intent.ACTION_SEND)
                .setType(MIME_ZIP)
                .putExtra(Intent.EXTRA_STREAM, uri)
                .putExtra(Intent.EXTRA_SUBJECT, name)
                .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
        send.setClipData(ClipData.newRawUri(name, uri));
        Intent chooser = Intent.createChooser(send, "发送故障包").addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        activity.runOnUiThread(() -> {
            try {
                activity.startActivity(chooser);
            } catch (Exception ignored) {
            }
        });
        return "";
    }

    @Override
    public boolean onCreate() {
        return true;
    }

    private File resolve(Uri uri) throws FileNotFoundException {
        Context ctx = getContext();
        String seg = uri != null ? uri.getLastPathSegment() : null;
        if (ctx == null || seg == null || !NAME.matcher(seg).matches() || !("/" + seg).equals(uri.getPath())) {
            throw new FileNotFoundException("unsupported uri");
        }
        File f = new File(dir(ctx), seg);
        if (!f.isFile()) throw new FileNotFoundException("zip missing");
        return f;
    }

    @Override
    public String getType(Uri uri) {
        try {
            resolve(uri);
            return MIME_ZIP;
        } catch (FileNotFoundException e) {
            return null;
        }
    }

    @Override
    public Cursor query(Uri uri, String[] projection, String selection, String[] selectionArgs, String sortOrder) {
        try {
            File f = resolve(uri);
            String[] cols = (projection != null && projection.length > 0)
                    ? projection
                    : new String[]{OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE};
            MatrixCursor cur = new MatrixCursor(cols, 1);
            Object[] row = new Object[cols.length];
            for (int i = 0; i < cols.length; i++) {
                if (OpenableColumns.DISPLAY_NAME.equals(cols[i])) row[i] = f.getName();
                else if (OpenableColumns.SIZE.equals(cols[i])) row[i] = f.length();
            }
            cur.addRow(row);
            return cur;
        } catch (FileNotFoundException e) {
            return null;
        }
    }

    @Override
    public ParcelFileDescriptor openFile(Uri uri, String mode) throws FileNotFoundException {
        if (!"r".equals(mode)) throw new SecurityException("read-only");
        return ParcelFileDescriptor.open(resolve(uri), ParcelFileDescriptor.MODE_READ_ONLY);
    }

    @Override
    public Uri insert(Uri uri, ContentValues values) {
        throw new UnsupportedOperationException();
    }

    @Override
    public int delete(Uri uri, String selection, String[] selectionArgs) {
        throw new UnsupportedOperationException();
    }

    @Override
    public int update(Uri uri, ContentValues values, String selection, String[] selectionArgs) {
        throw new UnsupportedOperationException();
    }
}
