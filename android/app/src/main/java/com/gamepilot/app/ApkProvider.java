package com.gamepilot.app;

import android.content.ContentProvider;
import android.content.ContentValues;
import android.content.Context;
import android.database.Cursor;
import android.database.MatrixCursor;
import android.net.Uri;
import android.os.ParcelFileDescriptor;
import android.provider.OpenableColumns;

import java.io.File;
import java.io.FileNotFoundException;

/**
 * Minimal framework-only ContentProvider for handing a verified update APK to Android's package installer
 * without pulling in androidx FileProvider. Only serves cache/update/update.apk (no arbitrary path access).
 */
public final class ApkProvider extends ContentProvider {
    static final String MIME_APK = "application/vnd.android.package-archive";
    static final String PATH = "/update.apk";

    static File apkFile(Context ctx) {
        return new File(new File(ctx.getCacheDir(), "update"), "update.apk");
    }

    static Uri apkUri(Context ctx) {
        return new Uri.Builder()
                .scheme("content")
                .authority(ctx.getPackageName() + ".apkprovider")
                .path(PATH)
                .build();
    }

    @Override
    public boolean onCreate() {
        return true;
    }

    private File resolve(Uri uri) throws FileNotFoundException {
        Context ctx = getContext();
        if (ctx == null || uri == null || !PATH.equals(uri.getPath())) {
            throw new FileNotFoundException("unsupported uri");
        }
        File f = apkFile(ctx);
        if (!f.isFile()) throw new FileNotFoundException("apk missing");
        return f;
    }

    @Override
    public String getType(Uri uri) {
        return PATH.equals(uri != null ? uri.getPath() : null) ? MIME_APK : null;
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
                if (OpenableColumns.DISPLAY_NAME.equals(cols[i])) row[i] = "AutoLabs-update.apk";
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
