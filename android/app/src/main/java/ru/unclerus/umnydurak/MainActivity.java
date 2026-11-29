package ru.unclerus.umnydurak;

import android.app.Activity;
import android.content.res.AssetManager;
import android.graphics.Color;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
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

import com.chaquo.python.Python;

import java.io.BufferedReader;
import java.io.File;
import java.io.FileReader;
import java.io.FileWriter;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.io.Writer;
import java.net.HttpURLConnection;
import java.net.Inet4Address;
import java.net.InetAddress;
import java.net.NetworkInterface;
import java.net.ServerSocket;
import java.net.URL;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;

/**
 * Экран приложения: сверху адрес для других игроков, ниже — сама игра.
 *
 * Python-сервер запускается в фоновом потоке и слушает все интерфейсы, поэтому
 * к планшету можно подключиться с телефонов в той же сети или через точку
 * доступа самого планшета. Никакого второго клиента нет: в WebView открыт
 * обычный адрес http://127.0.0.1:порт, тот же, что и в браузере на компьютере.
 */
public class MainActivity extends Activity {
    private static final int FIRST_PORT = 8777;
    private static final int LAST_PORT = 8799;
    /** Версия содержимого assets: при её смене распакованные файлы обновятся. */

    private WebView web;
    private TextView addrView;
    private TextView addrIcon;
    private LinearLayout addrPanel;
    private int port = FIRST_PORT;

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

    /** Запуск: распаковка файлов, подбор порта, поток с Python и ожидание ответа. */
    private void startServer() {
        new Thread(() -> {
            try {
                File dataDir = getFilesDir();
                copyAssets(dataDir);
                File base = new File(dataDir, "app");
                port = pickPort();
                Python.getInstance().getModule("durak_android")
                        .callAttr("start", base.getAbsolutePath(), port);
            } catch (Throwable e) {
                showError("Сервер не запустился: " + e);
            }
        }, "durak-server").start();

        new Thread(() -> {
            if (waitHealthy()) {
                runOnUiThread(() -> {
                    web.loadUrl("http://127.0.0.1:" + port + "/");
                    updateAddress();
                });
            }
        }, "durak-wait").start();
    }

    private boolean waitHealthy() {
        for (int i = 0; i < 120; i++) {
            try {
                HttpURLConnection c = (HttpURLConnection)
                        new URL("http://127.0.0.1:" + port + "/api/health").openConnection();
                c.setConnectTimeout(500);
                c.setReadTimeout(500);
                int code = c.getResponseCode();
                c.disconnect();
                if (code == 200) {
                    return true;
                }
            } catch (Exception ignored) {
                // сервер ещё поднимается
            }
            try {
                Thread.sleep(250);
            } catch (InterruptedException e) {
                return false;
            }
        }
        showError("Сервер не ответил за 30 секунд");
        return false;
    }

    /** Повторная загрузка страницы, если WebView не успел за сервером. */
    private void retryLoad(WebView view, int attempt) {
        if (attempt >= 8 || port == 0) return;
        view.postDelayed(() -> {
            String url = "http://127.0.0.1:" + port + "/";
            if (!url.equals(view.getUrl())) view.loadUrl(url);
        }, 700L + attempt * 400L);
    }

    /** Первый свободный порт из диапазона — чтобы приложение не конфликтовало. */
    private int pickPort() {
        for (int candidate = FIRST_PORT; candidate <= LAST_PORT; candidate++) {
            try (ServerSocket probe = new ServerSocket(candidate)) {
                probe.setReuseAddress(true);
                return candidate;
            } catch (Exception ignored) {
                // порт занят — пробуем следующий
            }
        }
        return FIRST_PORT;
    }

    private void updateAddress() {
        List<String> ips = localAddresses();
        StringBuilder text = new StringBuilder();
        text.append("Этот планшет: http://127.0.0.1:").append(port);
        if (!ips.isEmpty()) {
            /* адресов может быть несколько (Wi-Fi и своя точка доступа) —
               показываем все: игроки должны взять тот, который виден им */
            text.append("\nДругие игроки (та же сеть):");
            for (int i = 0; i < ips.size() && i < 3; i++) {
                text.append(i == 0 ? " " : "  ").append("http://").append(ips.get(i)).append(':').append(port);
            }
        } else {
            text.append("\nНет сети: включите Wi-Fi или точку доступа");
        }
        addrView.setText(text);
    }

    private List<String> localAddresses() {
        List<String> result = new ArrayList<>();
        try {
            for (NetworkInterface ni : Collections.list(NetworkInterface.getNetworkInterfaces())) {
                if (!ni.isUp() || ni.isLoopback() || ni.isVirtual()) {
                    continue;
                }
                for (InetAddress ia : Collections.list(ni.getInetAddresses())) {
                    if (ia instanceof Inet4Address && !ia.isLoopbackAddress()) {
                        result.add(ia.getHostAddress());
                    }
                }
            }
        } catch (Exception ignored) {
            // останется пустой список — покажем подсказку про сеть
        }
        return result;
    }

    private void showError(String message) {
        runOnUiThread(() -> {
            addrView.setText(message);
            showAddressPanel();  /* ошибку надо показать, а не спрятать за значком */
        });
    }

    /** Копирует assets/app (server/ и static/) в каталог данных приложения. */
    private void copyAssets(File base) throws Exception {
        /* метка — время установки пакета: после обновления APK файлы игры
           перезаписываются, при обычном запуске копирование пропускается */
        long stamp = 0;
        try {
            stamp = getPackageManager().getPackageInfo(getPackageName(), 0).lastUpdateTime;
        } catch (Exception ignored) {
            // не смогли узнать время установки — копируем каждый раз
        }
        File marker = new File(base, ".assets");
        if (marker.exists()) {
            try (BufferedReader r = new BufferedReader(new FileReader(marker))) {
                if (Long.toString(stamp).equals(String.valueOf(r.readLine()).trim())) {
                    return;
                }
            } catch (Exception ignored) {
                // битая метка — просто копируем заново
            }
        }
        copyDir("app", base);
        try (Writer w = new FileWriter(marker)) {
            w.write(Long.toString(stamp));
        } catch (Exception ignored) {
            // метку записать не удалось — не страшно, скопируем в следующий раз
        }
    }

    private void copyDir(String assetPath, File base) throws Exception {
        AssetManager am = getAssets();
        InputStream probe = null;
        try {
            probe = am.open(assetPath);
        } catch (Exception ignored) {
            // это каталог
        }
        if (probe != null) {
            File dest = new File(base, assetPath);
            File parent = dest.getParentFile();
            if (parent != null) {
                //noinspection ResultOfMethodCallIgnored
                parent.mkdirs();
            }
            try (InputStream in = probe; OutputStream out = new FileOutputStream(dest)) {
                byte[] buf = new byte[16384];
                int n;
                while ((n = in.read(buf)) > 0) {
                    out.write(buf, 0, n);
                }
            }
            return;
        }
        String[] children = am.list(assetPath);
        if (children == null) {
            return;
        }
        for (String child : children) {
            copyDir(assetPath + "/" + child, base);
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
