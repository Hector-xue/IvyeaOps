package com.ivyea.ops.mobile;

import android.app.job.JobParameters;
import android.app.job.JobService;

/** Scheduled checks do not require the UI process to stay alive. */
public final class ReminderJob extends JobService {
    private ReminderEngine.Batch batch;

    @Override public boolean onStartJob(JobParameters params) {
        batch = new ReminderEngine.Batch(this, () -> {
            batch = null;
            jobFinished(params, false);
            Alerts.schedule(this);
        });
        return true;
    }

    @Override public boolean onStopJob(JobParameters params) {
        if (batch != null) batch.stop();
        batch = null;
        return false;
    }
}
