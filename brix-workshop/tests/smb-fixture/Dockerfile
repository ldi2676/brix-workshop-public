FROM brix-workshop-worker:latest
RUN apt-get update && apt-get install -y --no-install-recommends samba && rm -rf /var/lib/apt/lists/* \
    && useradd --uid 1000 --no-create-home --shell /usr/sbin/nologin workshop-test
COPY smb.conf /etc/samba/smb.conf
ENTRYPOINT ["/bin/sh", "-c", "printf '%s\\n%s\\n' \"$SMB_TEST_PASSWORD\" \"$SMB_TEST_PASSWORD\" | smbpasswd -s -a workshop-test >/dev/null && exec smbd --foreground --no-process-group --debug-stdout"]
