package com.gamepilot.app;

import android.app.Activity;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.Paint;
import android.os.Bundle;
import android.view.Display;
import android.view.MotionEvent;
import android.view.View;
import android.view.WindowInsets;

/** Shell-only target on a disposable display. The video stream is the acknowledgement channel. */
public final class DisplayTestActivity extends Activity {
    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        Display display = getDisplay();
        if (display == null || display.getDisplayId() == Display.DEFAULT_DISPLAY ||
                display.getDisplayId() != getIntent().getIntExtra("target", -1)) {
            finishAndRemoveTask();
            return;
        }
        getWindow().setDecorFitsSystemWindows(false);
        View target = new View(this) {
            final Paint paint = new Paint();
            int count;
            float x, y;
            @Override protected void onDraw(Canvas canvas) {
                canvas.drawColor(Color.rgb(18, 26, 40));
                // State marker changes on every tap. Actual touch location is drawn separately.
                paint.setColor(Color.rgb(230, 40 + 30 * count, 200));
                canvas.drawRect(getWidth() * .22f, getHeight() * .22f,
                        getWidth() * .28f, getHeight() * .28f, paint);
                if (count > 0) {
                    paint.setColor(Color.rgb(30, 235, 110));
                    canvas.drawCircle(x, y, getHeight() * .012f, paint);
                }
            }
            @Override public boolean onTouchEvent(MotionEvent event) {
                if (event.getActionMasked() == MotionEvent.ACTION_UP && count < 5) {
                    x = event.getX();
                    y = event.getY();
                    count++;
                    invalidate();
                }
                return true;
            }
        };
        setContentView(target);
        target.post(() -> {
            if (target.getWindowInsetsController() != null)
                target.getWindowInsetsController().hide(WindowInsets.Type.systemBars());
        });
        target.postDelayed(this::finishAndRemoveTask, 60000);
    }
}
