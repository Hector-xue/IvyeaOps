package com.ivyea.ops.mobile;

import android.content.Context;
import android.content.SharedPreferences;
import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyProperties;
import android.util.Base64;
import java.io.IOException;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import java.security.KeyStore;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.Set;
import javax.crypto.Cipher;
import javax.crypto.KeyGenerator;
import javax.crypto.SecretKey;
import javax.crypto.spec.GCMParameterSpec;
import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;
import com.ivyea.ops.mobile.Computers.Device;
import com.ivyea.ops.mobile.FeedPolicy.Event;

/** One encrypted record and one non-exportable key per address book entry. Worker threads only. */
final class AlertVault {
    static final class Binding {
        final String token, remoteId;
        final FeedPolicy.History history = new FeedPolicy.History();
        ArrayList<Event> events = new ArrayList<>();
        long expiresAt, updated;
        boolean muted;
        String ticket = "", target = "";

        Binding(JSONObject json) throws JSONException {
            token = json.getString("token");
            remoteId = json.getString("device_id");
            expiresAt = json.getLong("expires_at");
            if (!FeedPolicy.validToken(token) || !FeedPolicy.validDevice(remoteId) || expiresAt <= 0)
                throw new JSONException("Invalid binding");
        }

        Event event(String id) {
            for (Event event : events) if (event.id.equals(id)) return event;
            return null;
        }

        private JSONObject encode() throws JSONException {
            JSONArray records = new JSONArray();
            for (Event e : events) {
                records.put(new JSONObject().put("id", e.id).put("kind", e.kind).put("label", e.label)
                        .put("href", e.href).put("at", e.at));
            }
            return new JSONObject().put("token", token).put("device_id", remoteId)
                    .put("expires_at", expiresAt).put("updated", updated).put("muted", muted)
                    .put("initialized", history.initialized).put("seen", new JSONArray(history.seen))
                    .put("unread", new JSONArray(history.unread)).put("events", records)
                    .put("ticket", ticket).put("target", target);
        }

        private static Binding decode(JSONObject obj) throws JSONException {
            Binding b = new Binding(obj);
            b.updated = obj.getLong("updated");
            b.muted = obj.getBoolean("muted");
            b.history.initialized = obj.getBoolean("initialized");
            b.ticket = obj.getString("ticket");
            b.target = obj.getString("target");
            restore(obj.getJSONArray("seen"), b.history.seen);
            restore(obj.getJSONArray("unread"), b.history.unread);
            b.events = parse(obj.getJSONArray("events"));
            return b;
        }

        private static void restore(JSONArray ids, Set<String> set) throws JSONException {
            for (int i = 0; i < ids.length(); i++) set.add(ids.getString(i));
        }

        static ArrayList<Event> parse(JSONArray array) throws JSONException {
            if (array.length() > 100) throw new JSONException("Too many entries");
            ArrayList<Event> events = new ArrayList<>();
            Set<String> ids = new HashSet<>();
            for (int i = 0; i < array.length(); i++) {
                JSONObject o = array.getJSONObject(i);
                try {
                    Event e = new Event(o.getString("id"), o.getString("kind"), o.getString("label"),
                            o.getString("href"), o.getLong("at"));
                    if (ids.add(e.id)) events.add(e);
                } catch (IllegalArgumentException invalid) {
                    throw new JSONException("Untrusted event");
                }
            }
            return events;
        }

        void cancelTap() {
            ticket = target = "";
        }
    }

    private final SharedPreferences prefs;
    private final Device device;
    private final String alias;
    private static final String PROVIDER = "AndroidKeyStore";

    AlertVault(Context context, Device d) {
        prefs = context.getSharedPreferences("alerts", Context.MODE_PRIVATE);
        device = d;
        alias = "com.ivyea.ops.mobile.alerts." + d.id;
    }

    boolean exists() {
        return prefs.contains(device.id);
    }

    boolean needsPairing() {
        return prefs.getBoolean("invalid:" + device.id, false);
    }

    private KeyStore store() throws GeneralSecurityException, IOException {
        KeyStore ks = KeyStore.getInstance(PROVIDER);
        ks.load(null);
        return ks;
    }

    void prepare() throws GeneralSecurityException, IOException {
        if (store().containsAlias(alias)) return;
        KeyGenerator generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, PROVIDER);
        generator.init(new KeyGenParameterSpec.Builder(alias,
                KeyProperties.PURPOSE_ENCRYPT | KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM).setKeySize(256)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE).build());
        generator.generateKey();
    }

    private SecretKey key() throws GeneralSecurityException, IOException {
        SecretKey key = (SecretKey) store().getKey(alias, null);
        if (key == null) throw new GeneralSecurityException("Missing key");
        return key;
    }

    Binding read() throws GeneralSecurityException, IOException, JSONException {
        String stored = prefs.getString(device.id, null);
        if (stored == null) return null;
        byte[] bytes = Base64.decode(stored, Base64.NO_WRAP);
        if (bytes.length < 28) throw new GeneralSecurityException("Invalid envelope");
        Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding");
        cipher.init(Cipher.DECRYPT_MODE, key(), new GCMParameterSpec(128, bytes, 0, 12));
        cipher.updateAAD(FeedPolicy.scope(device.id, device.endpoint.origin));
        byte[] raw = cipher.doFinal(bytes, 12, bytes.length - 12);
        return Binding.decode(new JSONObject(new String(raw, StandardCharsets.UTF_8)));
    }

    void save(Binding b) throws GeneralSecurityException, IOException, JSONException {
        Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding");
        cipher.init(Cipher.ENCRYPT_MODE, key());
        cipher.updateAAD(FeedPolicy.scope(device.id, device.endpoint.origin));
        byte[] data = cipher.doFinal(b.encode().toString().getBytes(StandardCharsets.UTF_8));
        byte[] iv = cipher.getIV();
        if (iv.length != 12) throw new GeneralSecurityException("Unexpected IV length");
        byte[] envelope = ByteBuffer.allocate(12 + data.length).put(iv).put(data).array();
        if (!prefs.edit().putString(device.id, Base64.encodeToString(envelope, Base64.NO_WRAP))
                .remove("invalid:" + device.id).commit()) throw new IOException("Store failed");
    }

    void clear(boolean invalid) {
        SharedPreferences.Editor edit = prefs.edit().remove(device.id);
        if (invalid) edit.putBoolean("invalid:" + device.id, true);
        else edit.remove("invalid:" + device.id);
        edit.commit();
        try { store().deleteEntry(alias); }
        catch (GeneralSecurityException | IOException ignored) {
            // The ciphertext has been dropped. Never fall back to a plaintext credential.
        }
    }
}
