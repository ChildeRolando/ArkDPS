package org.arkdps.owned.armprobe;

import android.app.Activity;
import android.os.Bundle;
import android.widget.TextView;

public final class MainActivity extends Activity {
    private static native long selfCheck();

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        boolean ready;
        try {
            System.loadLibrary("ark_owned_probe");
            ready = selfCheck() == 645L;
        } catch (LinkageError | RuntimeException error) {
            ready = false;
        }
        TextView view = new TextView(this);
        view.setText(ready ? "ARKDPS OWNED ARM64 READY" : "ARKDPS OWNED ARM64 FAILED");
        setContentView(view);
    }
}
