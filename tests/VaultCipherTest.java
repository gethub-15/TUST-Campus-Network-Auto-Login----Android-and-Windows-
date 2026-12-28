package com.codex.campuslogin;

import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import java.util.Arrays;
import javax.crypto.KeyGenerator;
import javax.crypto.SecretKey;

/** Offline JCE checks. Device Keystore integration requires an Android test device. */
public final class VaultCipherTest {
    private static void reject(SecretKey key, byte[] bytes) throws Exception {
        try {
            VaultCipher.decrypt(key, bytes);
            throw new AssertionError("Unexpected success");
        } catch (GeneralSecurityException expected) {
            // A damaged record must not be read.
        }
    }

    public static void main(String[] args) throws Exception {
        KeyGenerator generator = KeyGenerator.getInstance("AES");
        generator.init(256);
        SecretKey key = generator.generateKey();
        byte[] data = "{\"account\":\"10000001\",\"password\":\"test-only-中文1234\"}".getBytes(StandardCharsets.UTF_8);
        byte[] saved = VaultCipher.encrypt(key, data);
        if (!Arrays.equals(VaultCipher.decrypt(key, saved), data)) throw new AssertionError();
        if (Arrays.equals(VaultCipher.encrypt(key, data), saved)) throw new AssertionError();
        reject(generator.generateKey(), saved);
        reject(key, Arrays.copyOf(saved, 15));
        saved[saved.length-1] ^= 1;
        reject(key, saved);
        System.out.println("PASS AES-GCM round trip, random IV, wrong key, incomplete and corrupted data");
    }
}
