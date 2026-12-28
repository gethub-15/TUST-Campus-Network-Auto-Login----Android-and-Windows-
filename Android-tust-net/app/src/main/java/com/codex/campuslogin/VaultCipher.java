package com.codex.campuslogin;

import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import javax.crypto.Cipher;
import javax.crypto.SecretKey;
import javax.crypto.spec.GCMParameterSpec;

/** v1 storage: 12-byte random IV, ciphertext and 128-bit authentication tag. */
final class VaultCipher {
    private static final int IV_BYTES = 12;
    private static final byte[] CONTEXT =
            "com.codex.campuslogin/campus_login/v1".getBytes(StandardCharsets.UTF_8);

    static byte[] encrypt(SecretKey key, byte[] value) throws GeneralSecurityException {
        Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding");
        cipher.init(Cipher.ENCRYPT_MODE, key);
        cipher.updateAAD(CONTEXT);
        byte[] iv = cipher.getIV();
        if (iv == null || iv.length != IV_BYTES) throw new GeneralSecurityException("Invalid IV");
        byte[] body = cipher.doFinal(value);
        byte[] result = new byte[IV_BYTES + body.length];
        System.arraycopy(iv, 0, result, 0, IV_BYTES);
        System.arraycopy(body, 0, result, IV_BYTES, body.length);
        return result;
    }

    static byte[] decrypt(SecretKey key, byte[] value) throws GeneralSecurityException {
        if (value.length < IV_BYTES + 16) throw new GeneralSecurityException("Missing data");
        Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding");
        cipher.init(Cipher.DECRYPT_MODE, key, new GCMParameterSpec(128, value, 0, IV_BYTES));
        cipher.updateAAD(CONTEXT);
        return cipher.doFinal(value, IV_BYTES, value.length - IV_BYTES);
    }
}
