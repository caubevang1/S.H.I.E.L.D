"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { trustPayClient } from "@/lib/api/client";
import { TrustPayApiError } from "@/lib/api/errors";

export type VoiceUiState =
  | "IDLE"
  | "REQUESTING_PERMISSION"
  | "RECORDING"
  | "TRANSCRIBING"
  | "TRANSCRIPT_REVIEW"
  | "THINKING"
  | "SPEAKING"
  | "ERROR";

export function useAssistantVoice(setComposerText: (text: string) => void) {
  const [voiceState, setVoiceState] = useState<VoiceUiState>("IDLE");
  const [voiceError, setVoiceError] = useState<string | null>(null);
  const [recordSeconds, setRecordSeconds] = useState(0);
  const [sttRetryAt, setSttRetryAt] = useState<number | null>(null);
  const sttQuotaExhausted = sttRetryAt !== null;
  const voiceRevisionRef = useRef(0);
  const sttAbortRef = useRef<AbortController | null>(null);
  const ttsAbortRef = useRef<AbortController | null>(null);
  const mediaStreamRef = useRef<MediaStream | null>(null);
  const mediaRecorderRef = useRef<MediaRecorder | null>(null);
  const audioChunksRef = useRef<Blob[]>([]);
  const ttsAudioRef = useRef<HTMLAudioElement | null>(null);
  const ttsBlobUrlRef = useRef<string | null>(null);
  const [speakingResponseId, setSpeakingResponseId] = useState<string | null>(null);
  const holdStartMsRef = useRef<number | null>(null);
  const startedThisPressRef = useRef(false);

  const isMountedRef = useRef(true);
  const recordTimerRef = useRef<number | null>(null);

  useEffect(() => {
    if (sttRetryAt === null || !Number.isFinite(sttRetryAt)) return;
    const timer = window.setTimeout(() => {
      setSttRetryAt(null);
      setVoiceError((message) => message?.startsWith("Bạn đã dùng hết") ? null : message);
    }, Math.max(0, sttRetryAt - Date.now()));
    return () => window.clearTimeout(timer);
  }, [sttRetryAt]);

  const clearRecordTimer = useCallback(() => {
    if (recordTimerRef.current !== null) {
      window.clearInterval(recordTimerRef.current);
      recordTimerRef.current = null;
    }
  }, []);

  const stopActiveMediaResources = useCallback(() => {
    clearRecordTimer();
    const recorder = mediaRecorderRef.current;
    if (recorder) {
      recorder.ondataavailable = null;
      recorder.onstop = null;
      if (recorder.state === "recording") {
        try {
          recorder.stop();
        } catch {
          // Ignore recorder stop errors during teardown.
        }
      }
      mediaRecorderRef.current = null;
    }
    if (mediaStreamRef.current) {
      mediaStreamRef.current.getTracks().forEach((t) => t.stop());
      mediaStreamRef.current = null;
    }
    audioChunksRef.current = [];
    setRecordSeconds(0);
  }, [clearRecordTimer]);

  useEffect(() => {
    isMountedRef.current = true;
    return () => {
      isMountedRef.current = false;
      voiceRevisionRef.current += 1;
      sttAbortRef.current?.abort();
      sttAbortRef.current = null;
      stopActiveMediaResources();
      ttsAbortRef.current?.abort();
      ttsAbortRef.current = null;
      if (ttsAudioRef.current) {
        ttsAudioRef.current.pause();
        ttsAudioRef.current = null;
      }
      if (ttsBlobUrlRef.current) {
        URL.revokeObjectURL(ttsBlobUrlRef.current);
        ttsBlobUrlRef.current = null;
      }
    };
  }, [stopActiveMediaResources]);

  useEffect(() => {
    if (
      voiceState !== "REQUESTING_PERMISSION" &&
      voiceState !== "RECORDING" &&
      voiceState !== "TRANSCRIBING" &&
      voiceState !== "TRANSCRIPT_REVIEW"
    ) {
      return;
    }
    const onKeyDown = (ev: KeyboardEvent) => {
      if (ev.key === "Escape") {
        ev.preventDefault();
        voiceRevisionRef.current += 1;
        sttAbortRef.current?.abort();
        sttAbortRef.current = null;
        stopActiveMediaResources();
        setComposerText("");
        setVoiceState("IDLE");
        setVoiceError(null);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [voiceState, stopActiveMediaResources, setComposerText]);

  useEffect(() => {
    if (voiceState !== "RECORDING") {
      clearRecordTimer();
      return;
    }
    recordTimerRef.current = window.setInterval(() => {
      setRecordSeconds((prev) => {
        if (prev + 1 >= 30) {
          clearRecordTimer();
          if (mediaRecorderRef.current?.state === "recording") {
            mediaRecorderRef.current.stop();
          }
          return 30;
        }
        return prev + 1;
      });
    }, 1000);
    return () => clearRecordTimer();
  }, [voiceState, clearRecordTimer]);

  function stopTtsPlayback() {
    ttsAbortRef.current?.abort();
    ttsAbortRef.current = null;
    if (ttsAudioRef.current) {
      ttsAudioRef.current.pause();
      ttsAudioRef.current = null;
    }
    if (ttsBlobUrlRef.current) {
      URL.revokeObjectURL(ttsBlobUrlRef.current);
      ttsBlobUrlRef.current = null;
    }
    setSpeakingResponseId(null);
    setVoiceState((prev) => (prev === "SPEAKING" ? "IDLE" : prev));
  }

  function bumpVoiceRevisionAndAbort(stopMedia = true) {
    voiceRevisionRef.current += 1;
    sttAbortRef.current?.abort();
    sttAbortRef.current = null;
    if (stopMedia) {
      stopActiveMediaResources();
    }
  }

  async function handleStartRecording() {
    if (
      sttQuotaExhausted ||
      voiceState === "REQUESTING_PERMISSION" ||
      voiceState === "RECORDING" ||
      voiceState === "TRANSCRIBING"
    ) {
      return;
    }
    // Barge-in: immediately interrupt TTS when user starts mic
    stopTtsPlayback();
    bumpVoiceRevisionAndAbort();
    setVoiceError(null);

    if (
      typeof navigator === "undefined" ||
      !navigator.mediaDevices?.getUserMedia ||
      typeof MediaRecorder === "undefined"
    ) {
      setVoiceState("ERROR");
      setVoiceError("Trình duyệt chưa hỗ trợ thu âm WebM/Opus. Vui lòng nhập bằng chữ.");
      return;
    }

    const mimeType = MediaRecorder.isTypeSupported("audio/webm;codecs=opus")
      ? "audio/webm;codecs=opus"
      : MediaRecorder.isTypeSupported("audio/webm")
        ? "audio/webm"
        : "";
    if (!mimeType) {
      setVoiceState("ERROR");
      setVoiceError("Thiết bị không hỗ trợ codec WebM/Opus. Vui lòng nhập bằng chữ.");
      return;
    }

    const capturedRevision = voiceRevisionRef.current;
    setVoiceState("REQUESTING_PERMISSION");
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      if (!isMountedRef.current || capturedRevision !== voiceRevisionRef.current) {
        stream.getTracks().forEach((t) => t.stop());
        return;
      }
      mediaStreamRef.current = stream;
      audioChunksRef.current = [];
      const recorder = new MediaRecorder(stream, { mimeType });
      mediaRecorderRef.current = recorder;

      recorder.ondataavailable = (ev) => {
        if (ev.data.size > 0) {
          audioChunksRef.current.push(ev.data);
        }
      };

      recorder.onstop = async () => {
        clearRecordTimer();
        stream.getTracks().forEach((t) => t.stop());
        if (mediaStreamRef.current === stream) {
          mediaStreamRef.current = null;
        }
        if (mediaRecorderRef.current === recorder) {
          mediaRecorderRef.current = null;
        }
        if (!isMountedRef.current || capturedRevision !== voiceRevisionRef.current) {
          audioChunksRef.current = [];
          return;
        }
        const blob = new Blob(audioChunksRef.current, { type: mimeType });
        audioChunksRef.current = [];
        if (blob.size === 0) {
          setVoiceState("IDLE");
          return;
        }
        setVoiceState("TRANSCRIBING");
        const controller = new AbortController();
        sttAbortRef.current = controller;
        try {
          const stt = await trustPayClient.transcribeAudio(blob, controller.signal);
          if (!isMountedRef.current || capturedRevision !== voiceRevisionRef.current) {
            return;
          }
          // VO-01: Populate editable review box; NEVER auto-submit.
          setComposerText(stt.transcript);
          setVoiceState("TRANSCRIPT_REVIEW");
        } catch (err) {
          if (err instanceof DOMException && err.name === "AbortError") {
            return;
          }
          if (!isMountedRef.current || capturedRevision !== voiceRevisionRef.current) {
            return;
          }
          if (err instanceof TrustPayApiError && err.code === "STT_QUOTA_EXHAUSTED") {
            setSttRetryAt(err.retryAfter ? Date.now() + err.retryAfter * 1_000 : Infinity);
          }
          setVoiceState("ERROR");
          setVoiceError(
            err instanceof Error ? err.message : "Không nhận dạng được giọng nói. Hãy gõ chữ."
          );
        }
      };

      recorder.start();
      setRecordSeconds(0);
      setVoiceState("RECORDING");
    } catch {
      if (!isMountedRef.current || capturedRevision !== voiceRevisionRef.current) {
        return;
      }
      stopActiveMediaResources();
      setVoiceState("ERROR");
      setVoiceError("Không được cấp quyền micro. Bạn vẫn có thể gõ yêu cầu bằng chữ.");
    }
  }

  const handleStopRecording = useCallback(() => {
    clearRecordTimer();
    holdStartMsRef.current = null;
    startedThisPressRef.current = false;
    if (mediaRecorderRef.current?.state === "recording") {
      mediaRecorderRef.current.stop();
    }
  }, [clearRecordTimer]);

  useEffect(() => {
    const onGlobalPointerUp = () => {
      const start = holdStartMsRef.current;
      holdStartMsRef.current = null;
      if (start !== null && Date.now() - start >= 350 && mediaRecorderRef.current?.state === "recording") {
        startedThisPressRef.current = false;
        handleStopRecording();
        return;
      }
      window.setTimeout(() => {
        startedThisPressRef.current = false;
      }, 0);
    };
    window.addEventListener("pointerup", onGlobalPointerUp);
    window.addEventListener("pointercancel", onGlobalPointerUp);
    return () => {
      window.removeEventListener("pointerup", onGlobalPointerUp);
      window.removeEventListener("pointercancel", onGlobalPointerUp);
    };
  }, [handleStopRecording]);

  function handleCancelVoice() {
    holdStartMsRef.current = null;
    startedThisPressRef.current = false;
    bumpVoiceRevisionAndAbort(true);
    setComposerText("");
    setVoiceState("IDLE");
    setVoiceError(null);
  }

  async function handlePlayTts(responseId: string) {
    if (speakingResponseId === responseId) {
      stopTtsPlayback();
      return;
    }
    bumpVoiceRevisionAndAbort(true);
    stopTtsPlayback();
    const controller = new AbortController();
    ttsAbortRef.current = controller;
    const capturedRevision = voiceRevisionRef.current;
    try {
      setVoiceState("SPEAKING");
      setSpeakingResponseId(responseId);
      setVoiceError(null);
      const mp3Blob = await trustPayClient.synthesizeSpeech(responseId, controller.signal);
      if (
        !isMountedRef.current ||
        controller.signal.aborted ||
        capturedRevision !== voiceRevisionRef.current
      ) {
        return;
      }
      const url = URL.createObjectURL(mp3Blob);
      ttsBlobUrlRef.current = url;
      const audio = new Audio(url);
      ttsAudioRef.current = audio;
      // Never auto-open mic when TTS finishes
      function releaseAudio() {
        if (ttsAudioRef.current === audio) stopTtsPlayback();
      }
      audio.onended = releaseAudio;
      audio.onerror = releaseAudio;
      await audio.play();
    } catch (err) {
      if (!isMountedRef.current || controller.signal.aborted || ttsAbortRef.current !== controller) return;
      stopTtsPlayback();
      setVoiceError(
        err instanceof Error ? err.message : "Không phát được giọng đọc tổng hợp. Hãy xem văn bản."
      );
    }
  }

  function startPress() {
    holdStartMsRef.current = Date.now();
    startedThisPressRef.current = true;
    void handleStartRecording();
  }

  function startFromKeyboard() {
    holdStartMsRef.current = null;
    startedThisPressRef.current = false;
    void handleStartRecording();
  }

  function stopFromButton() {
    if (startedThisPressRef.current) {
      startedThisPressRef.current = false;
      return;
    }
    handleStopRecording();
  }

  return {
    voiceState, setVoiceState, voiceError, setVoiceError, recordSeconds, sttQuotaExhausted,
    speakingResponseId, stopTtsPlayback, bumpVoiceRevisionAndAbort,
    startPress, startFromKeyboard, stopFromButton, handleCancelVoice, handlePlayTts,
  };
}

export type AssistantVoice = ReturnType<typeof useAssistantVoice>;
