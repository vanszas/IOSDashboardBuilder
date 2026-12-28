@echo off
title FFP Package Live Progress
powershell -NoProfile -Command "Get-Content 'D:\FFP\p4\Engine\Programs\AutomationTool\Saved\Logs\UBA-FamilyFeudEditor-Win64-Development.txt' -Tail 30 -Wait"
pause
