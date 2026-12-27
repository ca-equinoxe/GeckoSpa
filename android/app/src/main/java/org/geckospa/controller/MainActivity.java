package org.geckospa.controller;

import android.Manifest;
import android.annotation.SuppressLint;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.pm.PackageManager;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.TextView;

import androidx.activity.result.ActivityResultLauncher;
import androidx.activity.result.contract.ActivityResultContracts;
import androidx.annotation.Nullable;
import androidx.appcompat.app.AppCompatActivity;
import androidx.core.content.ContextCompat;

public class MainActivity extends AppCompatActivity {
    private final Handler handler = new Handler(Looper.getMainLooper());
    private WebView webView;
    private TextView statusView;
    private boolean pageLoaded;
    private int attempts;

    private final BroadcastReceiver serverReceiver = new BroadcastReceiver() {
        @Override
        public void onReceive(Context context, Intent intent) {
            if (SpaService.ACTION_FAILED.equals(intent.getAction())) {
                String error = intent.getStringExtra(SpaService.EXTRA_ERROR);
                statusView.setText(error == null ? getString(R.string.server_failed) : error);
                return;
            }
            loadController();
        }
    };

    private final ActivityResultLauncher<String> notificationPermission =
            registerForActivityResult(new ActivityResultContracts.RequestPermission(), granted -> startSpaService());

    @Override
    protected void onCreate(@Nullable Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        setContentView(R.layout.activity_main);
        webView = findViewById(R.id.webview);
        statusView = findViewById(R.id.status);
        configureWebView();
        IntentFilter filter = new IntentFilter();
        filter.addAction(SpaService.ACTION_READY);
        filter.addAction(SpaService.ACTION_FAILED);
        if (Build.VERSION.SDK_INT >= 33) {
            registerReceiver(serverReceiver, filter, Context.RECEIVER_NOT_EXPORTED);
        } else {
            registerReceiver(serverReceiver, filter);
        }
        if (Build.VERSION.SDK_INT >= 33
                && ContextCompat.checkSelfPermission(this, Manifest.permission.POST_NOTIFICATIONS)
                != PackageManager.PERMISSION_GRANTED) {
            notificationPermission.launch(Manifest.permission.POST_NOTIFICATIONS);
        } else {
            startSpaService();
        }
    }

    @Override
    protected void onDestroy() {
        unregisterReceiver(serverReceiver);
        handler.removeCallbacksAndMessages(null);
        super.onDestroy();
    }

    @Override
    public void onBackPressed() {
        if (webView.canGoBack()) {
            webView.goBack();
            return;
        }
        super.onBackPressed();
    }

    private void startSpaService() {
        Intent intent = new Intent(this, SpaService.class);
        ContextCompat.startForegroundService(this, intent);
        handler.post(this::pollServer);
    }

    private void pollServer() {
        if (pageLoaded) {
            return;
        }
        attempts += 1;
        new Thread(() -> {
            boolean ready = probe();
            handler.post(() -> {
                if (ready) {
                    loadController();
                } else if (attempts < 40) {
                    handler.postDelayed(this::pollServer, 500);
                } else {
                    statusView.setText(R.string.server_failed);
                }
            });
        }, "geckospa-probe").start();
    }

    private boolean probe() {
        java.net.HttpURLConnection connection = null;
        try {
            java.net.URL url = new java.net.URL("http://127.0.0.1:" + SpaService.PORT + "/api/state");
            connection = (java.net.HttpURLConnection) url.openConnection();
            connection.setConnectTimeout(400);
            connection.setReadTimeout(400);
            return connection.getResponseCode() == 200;
        } catch (Exception ignored) {
            return false;
        } finally {
            if (connection != null) {
                connection.disconnect();
            }
        }
    }

    private void loadController() {
        if (pageLoaded) {
            return;
        }
        pageLoaded = true;
        statusView.setVisibility(android.view.View.GONE);
        webView.setVisibility(android.view.View.VISIBLE);
        webView.loadUrl("http://127.0.0.1:" + SpaService.PORT + "/");
    }

    @SuppressLint("SetJavaScriptEnabled")
    private void configureWebView() {
        WebSettings settings = webView.getSettings();
        settings.setJavaScriptEnabled(true);
        settings.setDomStorageEnabled(true);
        settings.setDatabaseEnabled(true);
        settings.setMediaPlaybackRequiresUserGesture(false);
        webView.setWebChromeClient(new WebChromeClient());
        webView.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                String host = request.getUrl().getHost();
                return host == null || !(host.equals("127.0.0.1") || host.equals("localhost"));
            }
        });
    }
}
