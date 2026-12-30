package com.ivyea.ops.mobile;

import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.os.SystemClock;
import java.util.concurrent.TimeUnit;

/** Started only by a foreground user gesture. No renewal, wake lock or boot restart. */
public final class WatchService extends Service {
    static final String STOP = "com.ivyea.ops.mobile.STOP_WATCH";
    static final String SHOW = "com.ivyea.ops.mobile.SHOW_WATCH";
    private static final long LIMIT = TimeUnit.MINUTES.toMillis(15);
    private static long until;
    private final Handler handler = new Handler(Looper.getMainLooper());
    private ReminderEngine.Batch batch;

    static boolean active() { return until > SystemClock.elapsedRealtime(); }

    static void toggle(Context c) {
        Intent service = new Intent(c, WatchService.class);
        if (active()) c.stopService(service);
        else c.startForegroundService(service);
    }

    @Override public int onStartCommand(Intent intent, int flags, int startId) {
        if (intent == null || STOP.equals(intent.getAction())) {
            stopSelf();
        } else if (until == 0) {
            try {
                Alerts.setup(this);
                startForeground(Alerts.ONGOING, Alerts.ongoing(this, LIMIT));
                until = SystemClock.elapsedRealtime() + LIMIT;
                handler.postDelayed(this::stopSelf, LIMIT);
                poll();
            } catch (RuntimeException denied) {
                stopSelf();
            }
        }
        return START_NOT_STICKY;
    }

    private void poll() {
        if (!active() || !Alerts.enabled(this) || !ReminderEngine.any(this)) {
            stopSelf();
            return;
        }
        batch = new ReminderEngine.Batch(this, () -> {
            batch = null;
            handler.postDelayed(this::poll, 20000L);
        });
    }

    @Override public void onDestroy() {
        until = 0;
        handler.removeCallbacksAndMessages(null);
        if (batch != null) batch.stop();
        stopForeground(STOP_FOREGROUND_REMOVE);
        super.onDestroy();
    }

    @Override public void onTimeout(int startId, int fgsType) { stopSelf(); }
    @Override public IBinder onBind(Intent intent) { return null; }
}
