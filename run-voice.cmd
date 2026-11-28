@echo off
rem ===========================================================================
rem  mashiro voice-input launcher (double-click OK)
rem  Same as run.cmd but adds --voice (S3a always-listening ASR).
rem  Keep comments ASCII-only: cmd.exe parses .cmd in the OEM codepage.
rem
rem  usage:
rem    run-voice.cmd                 UI + tray + chat window + pet + voice input
rem    run-voice.cmd --no-tts        voice input but text-only replies (faster ASR test)
rem
rem  ASR test notes (see docs\asr-status.md):
rem    - config.json "asr".wake_word_enabled is currently false -> talk directly,
rem      no wake word needed.
rem    - with wake_word_enabled=false the 8s conversation window does NOT gate
rem      input: ANY VAD speech segment triggers a turn (TV/other speakers too),
rem      and there is no voice interrupt while the pet is speaking
rem      (capture is paused during playback to avoid self-hearing).
rem    - host log: _data\logs\run-*.log ; look for SenseVoice/listen/VAD lines.
rem ===========================================================================
setlocal
call "%~dp0run.cmd" --ui --spawn-pet --voice %*
