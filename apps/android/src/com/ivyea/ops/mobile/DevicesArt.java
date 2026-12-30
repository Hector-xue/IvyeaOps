package com.ivyea.ops.mobile;

import android.content.Context;
import android.graphics.Canvas;
import android.graphics.Paint;
import android.view.View;

/** Scalable, theme-matched computer and companion phone. */
final class DevicesArt extends View {
    private final boolean large;
    private final Paint pen = new Paint(Paint.ANTI_ALIAS_FLAG);

    DevicesArt(Context context, boolean large) {
        super(context);
        this.large = large;
        setImportantForAccessibility(IMPORTANT_FOR_ACCESSIBILITY_NO);
        pen.setStrokeCap(Paint.Cap.ROUND);
        pen.setStrokeJoin(Paint.Join.ROUND);
    }

    @Override protected void onMeasure(int width, int height) {
        int desired = (int) (getResources().getDisplayMetrics().density * (large ? 145 : 39));
        setMeasuredDimension(resolveSize(desired, width), resolveSize(desired, height));
    }

    private void fill(int color) {
        pen.setStyle(Paint.Style.FILL);
        pen.setColor(color);
    }

    private void stroke(int color, float size) {
        pen.setStyle(Paint.Style.STROKE);
        pen.setColor(color);
        pen.setStrokeWidth(size);
    }

    @Override protected void onDraw(Canvas c) {
        float scale = Math.min(getWidth() / (large ? 250f : 40f), getHeight() / (large ? 145f : 40f));
        c.translate(getWidth() / 2f, getHeight() / 2f);
        c.scale(scale, scale);
        if (!large) {
            fill(0xfff8eee7);
            c.drawRoundRect(-20, -20, 20, 20, 12, 12, pen);
            stroke(0xffaf4125, 1.65f);
            c.drawRoundRect(-10, -8, 10, 5, 2.5f, 2.5f, pen);
            c.drawLine(0, 5, 0, 9, pen);
            c.drawLine(-5, 9, 5, 9, pen);
            return;
        }
        fill(0xfffaf4eb);
        c.drawCircle(-23, -3, 66, pen);
        fill(0xfff6e4db);
        c.drawCircle(62, 22, 41, pen);
        fill(0xff25252a);
        c.drawRoundRect(-96, -42, 42, 42, 9, 9, pen);
        c.drawRect(-33, 41, -21, 50, pen);
        c.drawRoundRect(-53, 48, -1, 52, 2, 2, pen);
        fill(0xfffffefd);
        c.drawRoundRect(-91, -37, 37, 37, 5, 5, pen);
        fill(0xffebe9e6);
        c.drawRoundRect(-82, -28, -50, 28, 4, 4, pen);
        fill(0xfff9cbb9);
        c.drawRoundRect(-43, -28, 29, -3, 4, 4, pen);
        stroke(0xffce492b, 2.8f);
        c.drawLine(-35, -15, -8, -15, pen);
        stroke(0xffdad9d7, 4);
        c.drawLine(-40, 7, 24, 7, pen);
        c.drawLine(-40, 17, 10, 17, pen);
        fill(0xff25252a);
        c.drawRoundRect(54, -18, 99, 58, 8, 8, pen);
        fill(0xfffefcfa);
        c.drawRoundRect(58, -14, 95, 54, 5, 5, pen);
        fill(0xffe94d29);
        c.drawCircle(76, 18, 10, pen);
        stroke(0xffffffff, 2);
        c.drawLine(72, 18, 75, 21, pen);
        c.drawLine(75, 21, 81, 15, pen);
        stroke(0xff25252a, 2);
        c.drawLine(70, 49, 82, 49, pen);
        stroke(0xffe94d29, 2);
        c.drawArc(47, -28, 83, 8, 217, 65, false, pen);
        c.drawArc(42, -35, 86, 12, 216, 70, false, pen);
        c.drawArc(37, -42, 90, 14, 215, 73, false, pen);
    }
}
