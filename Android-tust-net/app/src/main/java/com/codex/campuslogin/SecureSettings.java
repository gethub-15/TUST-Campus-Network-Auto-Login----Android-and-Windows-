package com.codex.campuslogin;

import android.content.SharedPreferences;
import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyProperties;
import android.util.Base64;
import org.json.JSONObject;

import java.nio.charset.StandardCharsets;
import java.security.KeyStore;
import java.util.Arrays;
import java.util.HashMap;
import java.util.Map;
import javax.crypto.KeyGenerator;
import javax.crypto.SecretKey;

/** One authenticated record for the whole private preferences file, including legacy lock keys. */
final class SecureSettings {
    private static final String ALIAS = "tust.campus.local.v1";
    private static final String FIELD = "protected_v1";
    private final SharedPreferences disk;
    private final Runnable onFailure;
    private SecretKey key;
    private JSONObject values = new JSONObject();
    private boolean writable;

    SecureSettings(SharedPreferences disk, Runnable onFailure) {
        this.disk = disk;
        this.onFailure = onFailure;
        synchronized (SecureSettings.class) {
            try {
                boolean existing = disk.contains(FIELD);
                KeyStore ks = KeyStore.getInstance("AndroidKeyStore");
                ks.load(null);
                if (ks.containsAlias(ALIAS)) {
                    key = (SecretKey) ks.getKey(ALIAS, null);
                } else if (!existing) {
                    KeyGenerator kg = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore");
                    kg.init(new KeyGenParameterSpec.Builder(ALIAS,
                            KeyProperties.PURPOSE_ENCRYPT | KeyProperties.PURPOSE_DECRYPT)
                            .setKeySize(256)
                            .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                            .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                            .build());
                    key = kg.generateKey();
                }
                if (key == null) throw new IllegalStateException("Missing local key");
                if (existing) {
                    values = decode(disk.getString(FIELD, ""));
                } else {
                    Map<String, ?> old = disk.getAll();
                    if (!old.isEmpty()) {
                        JSONObject migrated = new JSONObject(old);
                        persist(migrated);
                        values = migrated;
                    }
                }
                writable = true;
            } catch (Exception failure) {
                // Never reset an unreadable vault, regenerate its key, or store unprotected data.
                onFailure.run();
            }
        }
    }

    private JSONObject decode(String text) throws Exception {
        byte[] raw = VaultCipher.decrypt(key, Base64.decode(text, Base64.NO_WRAP));
        try {
            return new JSONObject(new String(raw, StandardCharsets.UTF_8));
        } finally {
            Arrays.fill(raw, (byte) 0);
        }
    }

    private void persist(JSONObject next) throws Exception {
        byte[] raw = next.toString().getBytes(StandardCharsets.UTF_8);
        try {
            String encoded = Base64.encodeToString(VaultCipher.encrypt(key, raw), Base64.NO_WRAP);
            byte[] test = VaultCipher.decrypt(key, Base64.decode(encoded, Base64.NO_WRAP));
            try {
                if (!Arrays.equals(raw, test)) throw new IllegalStateException("Verification failed");
            } finally {
                Arrays.fill(test, (byte) 0);
            }
            // Only replace the v1.3 keys after encryption and verification succeeded.
            if (!disk.edit().clear().putString(FIELD, encoded).commit())
                throw new IllegalStateException("Storage unavailable");
        } finally {
            Arrays.fill(raw, (byte) 0);
        }
    }

    synchronized String getString(String name, String fallback) {
        return values.optString(name, fallback);
    }

    synchronized long getLong(String name, long fallback) {
        return values.optLong(name, fallback);
    }

    Editor edit() { return new Editor(); }

    final class Editor {
        private final Map<String, Object> changes = new HashMap<>();

        Editor putString(String k, String v) { changes.put(k, v); return this; }
        Editor putLong(String k, long v) { changes.put(k, v); return this; }
        Editor remove(String k) { changes.put(k, null); return this; }

        boolean apply() {
            synchronized (SecureSettings.this) {
                if (!writable) return false;
                try {
                    // Merge against the latest snapshot when both UI and a query update state.
                    synchronized (SecureSettings.class) {
                        JSONObject next = disk.contains(FIELD) ? decode(disk.getString(FIELD, "")) : new JSONObject();
                        for (Map.Entry<String, Object> entry : changes.entrySet())
                            next.put(entry.getKey(), entry.getValue());
                        persist(next);
                        values = next;
                    }
                    return true;
                } catch (Exception failure) {
                    writable = false;
                    onFailure.run();
                    return false;
                }
            }
        }
    }
}
