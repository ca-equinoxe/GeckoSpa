package org.geckospa.controller;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.pm.ServiceInfo;
import android.net.wifi.WifiManager;
import android.os.Build;
import android.os.IBinder;
import android.os.PowerManager;
import android.util.Log;

import androidx.core.app.NotificationCompat;

import com.chaquo.python.PyObject;
import com.chaquo.python.Python;

import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;

public class SpaService extends Service {
    public static final int PORT = 17808;
    public static final String ACTION_READY = "org.geckospa.controller.SERVER_READY";
    public static final String ACTION_FAILED = "org.geckospa.controller.SERVER_FAILED";
    public static final String EXTRA_ERROR = "error";

    private static final String TAG = "GeckoSpaService";
    private static final String CHANNEL_ID = "geckospa-controller";
    private static final int NOTIFICATION_ID = 10022;

    private WifiManager.MulticastLock multicastLock;
    private PowerManager.WakeLock wakeLock;
    private Thread starter;

    @Override
    public void onCreate() {
        super.onCreate();
        createChannel();
        startInForeground();
        acquireLocks();
        starter = new Thread(this::startPythonServer, "geckospa-python");
        starter.start();
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        return START_STICKY;
    }

    @Override
    public void onDestroy() {
        try {
            Python python = Python.getInstance();
            PyObject module = python.getModule("android_server");
            module.callAttr("stop");
        } catch (Exception error) {
            Log.w(TAG, "Python server stop failed", error);
        }
        releaseLocks();
        super.onDestroy();
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }

    private void startPythonServer() {
        try {
            File filesDir = getFilesDir();
            File staticDir = new File(filesDir, "static");
            copyAssetDir("static", staticDir);
            Python python = Python.getInstance();
            PyObject module = python.getModule("android_server");
            module.callAttr("start", filesDir.getAbsolutePath(), staticDir.getAbsolutePath(), PORT);
            sendBroadcast(new Intent(ACTION_READY).setPackage(getPackageName()));
        } catch (Exception error) {
            Log.e(TAG, "Unable to start the spa server", error);
            Intent failed = new Intent(ACTION_FAILED).setPackage(getPackageName());
            failed.putExtra(EXTRA_ERROR, error.getMessage());
            sendBroadcast(failed);
        }
    }

    private void copyAssetDir(String assetPath, File destination) throws IOException {
        String[] children = getAssets().list(assetPath);
        if (children == null || children.length == 0) {
            copyAssetFile(assetPath, destination);
            return;
        }
        if (!destination.exists() && !destination.mkdirs()) {
            throw new IOException("Could not create " + destination);
        }
        for (String child : children) {
            copyAssetDir(assetPath + "/" + child, new File(destination, child));
        }
    }

    private void copyAssetFile(String assetPath, File destination) throws IOException {
        File parent = destination.getParentFile();
        if (parent != null && !parent.exists() && !parent.mkdirs()) {
            throw new IOException("Could not create " + parent);
        }
        try (InputStream input = getAssets().open(assetPath);
             OutputStream output = new FileOutputStream(destination)) {
            byte[] buffer = new byte[8192];
            int read;
            while ((read = input.read(buffer)) != -1) {
                output.write(buffer, 0, read);
            }
        }
    }

    private void acquireLocks() {
        WifiManager wifi = (WifiManager) getApplicationContext().getSystemService(Context.WIFI_SERVICE);
        if (wifi != null) {
            multicastLock = wifi.createMulticastLock("geckospa-discovery");
            multicastLock.setReferenceCounted(false);
            multicastLock.acquire();
        }
        PowerManager power = (PowerManager) getSystemService(Context.POWER_SERVICE);
        if (power != null) {
            wakeLock = power.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "geckospa:controller");
            wakeLock.setReferenceCounted(false);
            wakeLock.acquire();
        }
    }

    private void releaseLocks() {
        if (multicastLock != null && multicastLock.isHeld()) {
            multicastLock.release();
        }
        if (wakeLock != null && wakeLock.isHeld()) {
            wakeLock.release();
        }
    }

    private void createChannel() {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) {
            return;
        }
        NotificationChannel channel = new NotificationChannel(
                CHANNEL_ID,
                getString(R.string.notification_channel),
                NotificationManager.IMPORTANCE_LOW
        );
        channel.setDescription(getString(R.string.notification_text));
        NotificationManager manager = getSystemService(NotificationManager.class);
        if (manager != null) {
            manager.createNotificationChannel(channel);
        }
    }

    private void startInForeground() {
        Intent launch = new Intent(this, MainActivity.class);
        PendingIntent pending = PendingIntent.getActivity(
                this,
                0,
                launch,
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE
        );
        Notification notification = new NotificationCompat.Builder(this, CHANNEL_ID)
                .setContentTitle(getString(R.string.app_name))
                .setContentText(getString(R.string.notification_text))
                .setSmallIcon(R.drawable.ic_stat_spa)
                .setContentIntent(pending)
                .setOngoing(true)
                .build();
        if (Build.VERSION.SDK_INT >= 34) {
            startForeground(NOTIFICATION_ID, notification, ServiceInfo.FOREGROUND_SERVICE_TYPE_CONNECTED_DEVICE);
        } else {
            startForeground(NOTIFICATION_ID, notification);
        }
    }
}
