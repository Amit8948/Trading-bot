#!/bin/bash
dnf install -y python3.11 python3.11-pip gcc python3.11-devel >/var/log/userdata.log 2>&1
mkdir -p /opt/groww-bot
chown ec2-user:ec2-user /opt/groww-bot
