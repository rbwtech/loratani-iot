from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.padding import PKCS7


class AesCipher:
    """AES-128 dengan padding blok 16, jadi 21 byte menjadi 32 byte sesuai protokol."""

    # shortcut: CBC tanpa MAC dan IV tetap supaya ukuran paket sesuai protokol, ganti ke AES-CCM
    # sebelum dipasang di lahan sungguhan.
    def __init__(self, key: bytes):
        self._cipher = Cipher(algorithms.AES128(key), modes.CBC(bytes(16)))

    def encrypt(self, raw: bytes) -> bytes:
        padder, encryptor = PKCS7(128).padder(), self._cipher.encryptor()
        return encryptor.update(padder.update(raw) + padder.finalize()) + encryptor.finalize()

    def decrypt(self, packet: bytes) -> bytes | None:
        decryptor, unpadder = self._cipher.decryptor(), PKCS7(128).unpadder()
        try:
            padded = decryptor.update(packet) + decryptor.finalize()
            return unpadder.update(padded) + unpadder.finalize()
        except ValueError:
            return None
