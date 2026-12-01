package ru.unclerus.umnydurak;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.pm.ServiceInfo;
import android.content.res.AssetManager;
import android.os.Build;
import android.os.IBinder;

import com.chaquo.python.Python;

import java.io.BufferedReader;
import java.io.File;
import java.io.FileOutputStream;
import java.io.FileReader;
import java.io.FileWriter;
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
 * Сервер игры как служба переднего плана.
 *
 * Раньше сервер запускался внутри экрана: после выхода из приложения процесс
 * продолжал жить невидимо, и порт оставался занятым. Теперь сервер живёт в
 * службе с постоянным уведомлением — в нём видно адрес и есть кнопка
 * «Остановить», которая гасит сервер и процесс целиком.
 */
public class ServerService extends Service {
    public static final String ACTION_STOP = "ru.unclerus.umnydurak.STOP_SERVER";
    private static final String CHANNEL = "server";
    private static final int NOTIFICATION_ID = 1;
    private static final int FIRST_PORT = 8777;
    private static final int LAST_PORT = 8799;

    /** Состояние, которое читает экран: порт, адреса и ошибка запуска. */
    public static volatile int port = 0;
    public static volatile boolean ready = false;
    public static volatile boolean running = false;
    public static volatile String error = null;
    public static volatile String addresses = "";

    private volatile boolean started = false;

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }

    @Override
    public void onCreate() {
        super.onCreate();
        createChannel();
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        if (intent != null && ACTION_STOP.equals(intent.getAction())) {
            stopServer();
            return START_NOT_STICKY;
        }
        startInForeground("Запускаю сервер…");
        if (!started) {
            started = true;
            running = true;
            new Thread(this::bootstrap, "durak-server").start();
        }
        return START_NOT_STICKY;
    }

    /** Запуск: распаковка файлов, подбор порта, Python и ожидание ответа. */
    private void bootstrap() {
        try {
            File dataDir = getFilesDir();
            copyAssets(dataDir);
            File base = new File(dataDir, "app");
            port = pickPort();
            updateAddresses();
            refresh("Сервер работает · " + shortAddresses());
            Python.getInstance().getModule("durak_android")
                    .callAttr("start", base.getAbsolutePath(), port);
        } catch (Throwable e) {
            error = "Сервер не запустился: " + e;
            refresh("Сервер не запустился");
        }
    }

    /** Кнопка «Остановить»: гасим Python, уведомление и процесс. */
    private void stopServer() {
        running = false;
        ready = false;
        try {
            Python.getInstance().getModule("durak_android").callAttr("stop");
        } catch (Throwable ignored) {
            // сервер мог не успеть подняться — процесс всё равно погасим
        }
        stopForeground(true);
        stopSelf();
        /* ждём, пока uvicorn закроет сокет, и убираем процесс целиком:
           иначе Android может оставить службу или WebView висеть */
        new Thread(() -> {
            try {
                Thread.sleep(400);
            } catch (InterruptedException ignored) {
                // гасим сразу
            }
            android.os.Process.killProcess(android.os.Process.myPid());
        }, "durak-stop").start();
    }

    private void createChannel() {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) {
            return;
        }
        NotificationManager nm = (NotificationManager) getSystemService(NOTIFICATION_SERVICE);
        NotificationChannel ch = new NotificationChannel(CHANNEL, "Сервер игры",
                NotificationManager.IMPORTANCE_LOW);
        ch.setDescription("Сервер «Умного дурака» для других игроков");
        ch.setShowBadge(false);
        nm.createNotificationChannel(ch);
    }

    private void startInForeground(String text) {
        Notification n = buildNotification(text);
        if (Build.VERSION.SDK_INT >= 29) {
            startForeground(NOTIFICATION_ID, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC);
        } else {
            startForeground(NOTIFICATION_ID, n);
        }
    }

    private void refresh(String text) {
        NotificationManager nm = (NotificationManager) getSystemService(NOTIFICATION_SERVICE);
        nm.notify(NOTIFICATION_ID, buildNotification(text));
    }

    private Notification buildNotification(String text) {
        Intent open = new Intent(this, MainActivity.class);
        open.setFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_CLEAR_TOP);
        int flags = PendingIntent.FLAG_UPDATE_CURRENT;
        if (Build.VERSION.SDK_INT >= 23) {
            flags |= PendingIntent.FLAG_IMMUTABLE;
        }
        PendingIntent openPi = PendingIntent.getActivity(this, 0, open, flags);

        Intent stop = new Intent(this, ServerService.class).setAction(ACTION_STOP);
        PendingIntent stopPi = PendingIntent.getService(this, 1, stop, flags);

        Notification.Builder b = Build.VERSION.SDK_INT >= Build.VERSION_CODES.O
                ? new Notification.Builder(this, CHANNEL)
                : new Notification.Builder(this);
        b.setSmallIcon(R.drawable.ic_stat_server)
                .setColor(0xFFE8B93B)
                .setContentTitle("Умный дурак")
                .setContentText(text)
                .setStyle(new Notification.BigTextStyle().bigText(text))
                .setContentIntent(openPi)
                .setOngoing(true)
                .setOnlyAlertOnce(true);
        b.addAction(new Notification.Action.Builder(null, "Остановить сервер", stopPi).build());
        return b.build();
    }

    private String shortAddresses() {
        if (addresses.isEmpty()) {
            return "http://127.0.0.1:" + port;
        }
        return "http://" + addresses.split(" ")[0] + ":" + port;
    }

    /** Адреса, по которым к планшету могут подключиться другие игроки. */
    public static void updateAddresses() {
        StringBuilder sb = new StringBuilder();
        for (String ip : localAddresses()) {
            if (sb.length() > 0) {
                sb.append(' ');
            }
            sb.append(ip);
        }
        addresses = sb.toString();
    }

    public static List<String> localAddresses() {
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
            // сети нет — останется пустой список
        }
        return result;
    }

    /** Ждём ответа сервера: true, если он поднялся за отведённое время. */
    public static boolean waitHealthy(int attempts) {
        for (int i = 0; i < attempts; i++) {
            int localPort = port;
            if (localPort > 0) {
                try {
                    HttpURLConnection c = (HttpURLConnection)
                            new URL("http://127.0.0.1:" + localPort + "/api/health").openConnection();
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
            }
            try {
                Thread.sleep(250);
            } catch (InterruptedException e) {
                return false;
            }
        }
        return false;
    }

    public static void stop(Context context) {
        Intent i = new Intent(context, ServerService.class).setAction(ACTION_STOP);
        context.startService(i);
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

    /** Копирует assets/app (server/ и static/) в каталог данных приложения. */
    private void copyAssets(File base) throws Exception {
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
            // метку записать не удалось — не страшно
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
}
