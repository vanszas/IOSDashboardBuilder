@echo off
title Mac Cook Live Progress
ssh -i "<PATH_TO_SSH_PRIVATE_KEY>" -o BatchMode=yes <MAC_USER>@<MAC_HOST> "tail -n 30 -F /tmp/cook_ios_maccook.log"
pause
