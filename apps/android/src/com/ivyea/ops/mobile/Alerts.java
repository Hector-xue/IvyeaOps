package com.ivyea.ops.mobile;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.job.JobInfo;
import android.app.job.JobScheduler;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.net.Uri;
import android.os.Build;
import java.util.concurrent.TimeUnit;

final class Alerts {
    static final String TAP = "com.ivyea.ops.mobile.NOTIFICATION";
    private static final String UPDATES = "task_updates", LIVE = "watching";
    private static final int JOB = 713, EVENT = 714;
    static final int ONGOING = 715;
    private static final int IMMUTABLE = PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT;

    static void setup(Context c) {
        NotificationManager manager = c.getSystemService(NotificationManager.class);
        NotificationChannel updates = new NotificationChannel(UPDATES, "任务提醒", NotificationManager.IMPORTANCE_DEFAULT);
        updates.setLockscreenVisibility(Notification.VISIBILITY_SECRET);
        manager.createNotificationChannel(updates);
        NotificationChannel live = new NotificationChannel(LIVE, "限时跟进", NotificationManager.IMPORTANCE_LOW);
        live.setShowBadge(false);
        manager.createNotificationChannel(live);
    }

    static boolean enabled(Context c) {
        NotificationManager manager = c.getSystemService(NotificationManager.class);
        if (Build.VERSION.SDK_INT >= 33 && c.checkSelfPermission(android.Manifest.permission.POST_NOTIFICATIONS)
                != android.content.pm.PackageManager.PERMISSION_GRANTED) return false;
        NotificationChannel channel = manager.getNotificationChannel(UPDATES);
        return manager.areNotificationsEnabled() && channel != null &&
                channel.getImportance() != NotificationManager.IMPORTANCE_NONE;
    }

    static Intent settings(Context c) {
        NotificationManager manager = c.getSystemService(NotificationManager.class);
        boolean channelBlocked = manager.areNotificationsEnabled() && !enabled(c);
        Intent settings = new Intent(channelBlocked
                ? android.provider.Settings.ACTION_CHANNEL_NOTIFICATION_SETTINGS
                : android.provider.Settings.ACTION_APP_NOTIFICATION_SETTINGS);
        if (channelBlocked) settings.putExtra(android.provider.Settings.EXTRA_CHANNEL_ID, UPDATES);
        return settings.putExtra(android.provider.Settings.EXTRA_APP_PACKAGE, c.getPackageName());
    }

    static boolean schedule(Context c) {
        try {
            JobScheduler jobs = c.getSystemService(JobScheduler.class);
            if (!ReminderEngine.any(c)) {
                jobs.cancel(JOB);
                return true;
            }
            if (jobs.getPendingJob(JOB) != null) return true;
            JobInfo info = new JobInfo.Builder(JOB, new ComponentName(c, ReminderJob.class))
                    .setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY)
                    .setPersisted(true).setPeriodic(TimeUnit.MINUTES.toMillis(15)).build();
            return jobs.schedule(info) == JobScheduler.RESULT_SUCCESS;
        } catch (RuntimeException denied) {
            return false;
        }
    }

    private static Notification.Builder base(Context c, String channel) {
        return new Notification.Builder(c, channel)
                .setSmallIcon(R.drawable.ic_update).setColor(0xffbf3923)
                .setLocalOnly(true).setVisibility(Notification.VISIBILITY_SECRET);
    }

    static void post(Context c, String id, String ticket) {
        try {
            setup(c);
            if (!enabled(c)) return;
            Intent tap = new Intent(c, MainActivity.class).setAction(TAP)
                    .setData(Uri.parse("ivyea-alert://local/" + ticket)).putExtra("id", id)
                    .addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP | Intent.FLAG_ACTIVITY_REORDER_TO_FRONT);
            Notification reminder = base(c, UPDATES).setContentTitle("任务有新动态")
                    .setContentText("打开 IvyeaOps 查看").setAutoCancel(true)
                    .setContentIntent(PendingIntent.getActivity(c, 0, tap, IMMUTABLE))
                    .setTimeoutAfter(TimeUnit.HOURS.toMillis(12)).build();
            c.getSystemService(NotificationManager.class).notify(id, EVENT, reminder);
        } catch (RuntimeException disabled) {
            // Permission or channel may have changed since the check. In-app history is unaffected.
        }
    }

    static void cancel(Context c, String id) {
        c.getSystemService(NotificationManager.class).cancel(id, EVENT);
    }

    static Notification ongoing(Context c, long duration) {
        Intent stop = new Intent(c, WatchService.class).setAction(WatchService.STOP);
        Intent back = new Intent(c, MainActivity.class).setAction(WatchService.SHOW)
                .addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP | Intent.FLAG_ACTIVITY_REORDER_TO_FRONT);
        return base(c, LIVE).setContentTitle("正在跟进任务").setContentText("轻触查看消息中心")
                .setWhen(System.currentTimeMillis() + duration).setUsesChronometer(true)
                .setChronometerCountDown(true).setOngoing(true).setOnlyAlertOnce(true)
                .setContentIntent(PendingIntent.getActivity(c, 1, back, IMMUTABLE))
                .addAction(new Notification.Action.Builder(
                        android.graphics.drawable.Icon.createWithResource(c, R.drawable.ic_update), "停止跟进",
                        PendingIntent.getService(c, 2, stop, IMMUTABLE)).build()).build();
    }
}
