"""Generate local-only MySQL credentials and a loopback TLS chain once."""
import argparse
import ipaddress
import os
import secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

PRIVATE = Path(__file__).resolve().parents[1] / ".local"


def create_database_files():
    directory = PRIVATE / "db"
    files = ("root_password", "migration_password", "app_password", "instance_id",
             "probe.cnf", "bootstrap.sql")
    if directory.exists():
        if not all((directory / filename).is_file() for filename in files):
            raise SystemExit("Incomplete DB files. Restore original credentials before continuing.")
        return
    directory.mkdir(mode=0o700)
    for filename in files[:4]:
        (directory / filename).write_text(secrets.token_hex(32), encoding="ascii")
    app = (directory / "app_password").read_text(encoding="ascii")
    instance = (directory / "instance_id").read_text(encoding="ascii")
    (directory / "probe.cnf").write_text(
        f"[client]\nuser=smartops_app\npassword={app}\n", encoding="ascii")
    # Hex values generated above only. Executed by the image on an empty data volume.
    (directory / "bootstrap.sql").write_text(
        f"""USE smartops_dev;
CREATE TABLE dev_identity (instance_id CHAR(64) NOT NULL PRIMARY KEY);
INSERT INTO dev_identity VALUES ('{instance}');
CREATE USER 'smartops_app'@'%' IDENTIFIED BY '{app}';
GRANT SELECT ON smartops_dev.* TO 'smartops_app'@'%';
""", encoding="ascii")


def create_tls_files(rotate):
    directory = PRIVATE / "tls"
    if directory.exists() and not rotate:
        if not all((directory / f).is_file() for f in ("ca.pem", "server.pem", "server.key")):
            raise SystemExit("Incomplete TLS files. Use --rotate-tls to replace the local trust chain.")
        return
    directory.mkdir(mode=0o700, exist_ok=True)
    now = datetime.now(timezone.utc)
    ca_key = ec.generate_private_key(ec.SECP256R1())
    server_key = ec.generate_private_key(ec.SECP256R1())
    issuer = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "SmartOps local development")])

    def cert(name, key, days, ca):
        return (x509.CertificateBuilder().issuer_name(issuer).subject_name(name)
                .serial_number(x509.random_serial_number()).public_key(key.public_key())
                .not_valid_before(now - timedelta(minutes=5))
                .not_valid_after(now + timedelta(days=days))
                .add_extension(x509.BasicConstraints(ca=ca, path_length=0 if ca else None),
                               critical=True)
                .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), False)
                .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()),
                               False)
                .add_extension(x509.KeyUsage(True, False, False, False, False, ca, ca, False, False),
                               critical=True))

    ca = cert(issuer, ca_key, 180, True).sign(ca_key, hashes.SHA256())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
    server = (cert(subject, server_key, 90, False)
              .add_extension(x509.SubjectAlternativeName([
                  x509.DNSName("localhost"), x509.IPAddress(ipaddress.ip_address("127.0.0.1"))
              ]), False)
              .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), False)
              .sign(ca_key, hashes.SHA256()))
    pem = serialization.Encoding.PEM
    (directory / "ca.pem").write_bytes(ca.public_bytes(pem))
    (directory / "server.pem").write_bytes(server.public_bytes(pem))
    (directory / "server.key").write_bytes(server_key.private_bytes(
        pem, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    # The CA private key is never persisted. Rotation replaces the entire local chain.


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rotate-tls", action="store_true")
    args = parser.parse_args()
    os.umask(0o077)
    PRIVATE.mkdir(mode=0o700, exist_ok=True)
    create_database_files()
    create_tls_files(args.rotate_tls)
    print("Local DB and TLS files prepared. No changes to system trust.")
