package ru.unclerus.umnydurak;

import android.app.Activity;
import android.content.Intent;
import android.graphics.Color;
import android.os.Bundle;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.view.WindowManager;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.TextView;

import java.util.List;

/**
 * Экран приложения: сверху адрес для других игроков, ниже — сама игра.
 *
 * Сам сервер живёт в {@link ServerService} — службе переднего плана с
 * постоянным уведомлением, поэтому его видно и можно остановить, даже когда
 * экран игры закрыт. Здесь только WebView с адресом http://127.0.0.1:порт.
 */
public class MainActivity extends Activity {
    private WebView web;
    private TextView addrView;
    private TextView addrIcon;
    private LinearLayout addrPanel;
    private int port = 0;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        setContentView(buildLayout());
        startServer();
    }

    private FrameLayout buildLayout() {
        /* Игра занимает весь экран. Адрес сервера нужен изредка — по значку
           «i» в углу открывается небольшая панель, остальное время её нет. */
        FrameLayout root = new FrameLayout(this);
        root.setBackgroundColor(Color.parseColor("#0f1512"));

        web = new WebView(this);
        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setAllowFileAccess(false);
        s.setAllowContentAccess(false);
        s.setMediaPlaybackRequiresUserGesture(false);
        web.setBackgroundColor(Color.parseColor("#0f1512"));
        /* страница открывается сразу после того, как сервер ответил на health,
           но WebView может успеть начать загрузку раньше — тогда повторяем */
        web.setWebViewClient(new WebViewClient() {
            @Override
            public void onReceivedError(WebView view, WebResourceRequest req, WebResourceError err) {
                if (req != null && req.isForMainFrame()) retryLoad(view, 0);
            }
        });
        root.addView(web, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));

        addrIcon = new TextView(this);
        addrIcon.setText("i");
        addrIcon.setTextSize(TypedValue.COMPLEX_UNIT_SP, 18);
        addrIcon.setTypeface(android.graphics.Typeface.SERIF, android.graphics.Typeface.BOLD_ITALIC);
        addrIcon.setGravity(Gravity.CENTER);
        addrIcon.setTextColor(Color.parseColor("#e8dcb5"));
        addrIcon.setBackgroundColor(Color.parseColor("#80151f1a"));
        addrIcon.setOnClickListener(v -> toggleAddressPanel());
        FrameLayout.LayoutParams iconParams = new FrameLayout.LayoutParams(
                dp(34), dp(34), Gravity.TOP | Gravity.START);
        iconParams.setMargins(dp(6), dp(6), 0, 0);
        root.addView(addrIcon, iconParams);

        addrPanel = new LinearLayout(this);
        addrPanel.setOrientation(LinearLayout.VERTICAL);
        addrPanel.setBackgroundColor(Color.parseColor("#ee151f1a"));
        addrPanel.setPadding(dp(12), dp(10), dp(12), dp(8));
        addrPanel.setVisibility(View.GONE);

        addrView = new TextView(this);
        addrView.setText("Запускаю сервер…");
        addrView.setTextColor(Color.parseColor("#e8dcb5"));
        addrView.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12);
        addrView.setTypeface(android.graphics.Typeface.MONOSPACE);
        addrPanel.addView(addrView, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));

        LinearLayout buttons = new LinearLayout(this);
        buttons.setOrientation(LinearLayout.HORIZONTAL);
        buttons.setGravity(Gravity.END);
        buttons.setPadding(0, dp(6), 0, 0);

        Button refresh = new Button(this);
        refresh.setText("Обновить");
        refresh.setAllCaps(false);
        refresh.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12);
        refresh.setOnClickListener(v -> updateAddress());
        buttons.addView(refresh);

        Button stop = new Button(this);
        stop.setText("Остановить сервер");
        stop.setAllCaps(false);
        stop.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12);
        stop.setOnClickListener(v -> ServerService.stop(this));
        buttons.addView(stop);

        Button close = new Button(this);
        close.setText("Скрыть");
        close.setAllCaps(false);
        close.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12);
        close.setOnClickListener(v -> addrPanel.setVisibility(View.GONE));
        buttons.addView(close);

        addrPanel.addView(buttons, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));

        FrameLayout.LayoutParams panelParams = new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT,
                Gravity.TOP);
        panelParams.setMargins(dp(8), dp(46), dp(8), 0);
        root.addView(addrPanel, panelParams);
        return root;
    }

    private void toggleAddressPanel() {
        if (addrPanel.getVisibility() == View.VISIBLE) {
            addrPanel.setVisibility(View.GONE);
            return;
        }
        updateAddress();
        showAddressPanel();
    }

    private void showAddressPanel() {
        addrPanel.setVisibility(View.VISIBLE);
        addrPanel.bringToFront();
        addrIcon.bringToFront();
    }

    private int dp(int value) {
        return Math.round(value * getResources().getDisplayMetrics().density);
    }

    /** Запуск службы сервера и ожидание его ответа. */
    private void startServer() {
        Intent intent = new Intent(this, ServerService.class);
        if (android.os.Build.VERSION.SDK_INT >= android.os.Build.VERSION_CODES.O) {
            startForegroundService(intent);
        } else {
            startService(intent);
        }

        new Thread(() -> {
            boolean ok = ServerService.waitHealthy(120);
            if (!ok && ServerService.error == null) {
                ServerService.error = "Сервер не ответил за 30 секунд";
            }
            port = ServerService.port;
            runOnUiThread(() -> {
                if (ServerService.error != null) {
                    showError(ServerService.error);
                    return;
                }
                web.loadUrl("http://127.0.0.1:" + port + "/");
                updateAddress();
            });
        }, "durak-wait").start();
    }

    private void requestNotificationPermission() {
        if (android.os.Build.VERSION.SDK_INT >= 33
                && checkSelfPermission(android.Manifest.permission.POST_NOTIFICATIONS)
                != android.content.pm.PackageManager.PERMISSION_GRANTED) {
            requestPermissions(new String[]{android.Manifest.permission.POST_NOTIFICATIONS}, 1);
        }
    }

    /** Повторная загрузка страницы, если WebView не успел за сервером. */
    private void retryLoad(WebView view, int attempt) {
        if (attempt >= 8 || port == 0) return;
        view.postDelayed(() -> {
            String url = "http://127.0.0.1:" + port + "/";
            if (!url.equals(view.getUrl())) view.loadUrl(url);
        }, 700L + attempt * 400L);
    }

    private void updateAddress() {
        ServerService.updateAddresses();
        int p = port != 0 ? port : ServerService.port;
        List<String> ips = ServerService.localAddresses();
        StringBuilder text = new StringBuilder();
        text.append("Этот планшет: http://127.0.0.1:").append(p);
        if (!ips.isEmpty()) {
            /* адресов может быть несколько (Wi-Fi и своя точка доступа) —
               показываем все: игроки должны взять тот, который виден им */
            text.append("\nДругие игроки (та же сеть):");
            for (int i = 0; i < ips.size() && i < 3; i++) {
                text.append(i == 0 ? " " : "  ").append("http://").append(ips.get(i))
                        .append(':').append(p);
            }
        } else {
            text.append("\nНет сети: включите Wi-Fi или точку доступа");
        }
        addrView.setText(text);
    }

    private void showError(String message) {
        runOnUiThread(() -> {
            addrView.setText(message);
            showAddressPanel();  /* ошибку надо показать, а не спрятать за значком */
        });
    }

    @Override
    protected void onResume() {
        super.onResume();
        /* спросить про уведомления нужно, когда экран уже виден:
           без них службу не остановить из шторки */
        requestNotificationPermission();
        /* если сервер уже работает, повторный старт службы обновит
           уведомление (например, после того как разрешили показ) */
        if (ServerService.running) {
            startService(new Intent(this, ServerService.class));
        }
    }

    @Override
    public void onBackPressed() {
        if (web != null && web.canGoBack()) {
            web.goBack();
        } else {
            super.onBackPressed();
        }
    }
}
