# SINTU Hindi Voice Profiles

SINTU ships two built-in, adult Hindi Piper profiles:

- \`pratham-adult-male\`
- \`priyamvada-adult-female\`

No child, adolescent, or elderly profile is assumed from an adult model. Those groups remain unavailable until the Owner installs a suitable local Piper model, listens to and verifies its capability, and adds a hash-pinned profile.

## Owner-managed configuration

Set \`SINTU_VOICE_PROFILES_FILE\` to a JSON file on the SINTU host. Keep model files and this configuration outside the public repository and never place credentials in it.

Example:

\`\`\`json
{
  "disabled_profile_ids": [],
  "profiles": [
    {
      "profile_id": "hindi-child-male",
      "display_name": "Child Hindi Male",
      "speaker": "male",
      "gender": "male",
      "age_groups": ["child"],
      "roles": ["child protagonist"],
      "model_path_env": "SINTU_CHILD_PIPER_MODEL",
      "model_sha256": "REPLACE_WITH_THE_MODEL_FILE_SHA256",
      "capabilities_verified": true,
      "enabled": true,
      "supported_emotions": []
    }
  ]
}
\`\`\`

Set \`SINTU_CHILD_PIPER_MODEL\` to the local model file path. The profile loader verifies that:

- The configuration and model are regular files, not symlinks.
- The model is non-empty and within the configured size bound.
- The model SHA-256 matches the configured digest.
- The profile explicitly declares Owner-verified age/gender capability.
- Gender matches the Piper speaker slot.
- Role restrictions, if supplied, match the character's actual role metadata.

Profiles can be added, replaced by profile ID, or disabled with \`enabled: false\` or \`disabled_profile_ids\`. A profile override in a render request is accepted only for an authenticated Owner and cannot bypass age/gender/role compatibility.

## Capability boundaries

The current Piper adapter supports male/female model selection but does not expose verified emotional acting controls. Therefore \`supported_emotions\` must remain empty; requested emotion is retained in metadata while the current output is reported as neutral/default delivery.

A configured age group is an Owner's explicit listening/acceptance assertion backed by a pinned model file; software cannot infer a speaker's perceived age or verify a character identity biometrically. Stable profile assignment means the same configured profile is reused for that character across scenes, not voice-cloning identity verification.

Production dialogue requires local Piper and FFmpeg/FFprobe. eSpeak and paid/cloud providers are not used as dialogue fallbacks.


## Render API dialogue input

The existing \`POST /api/render\` route accepts optional \`characters\` and \`dialogue_segments\`. Both must be supplied together. Scene indexes are 1-based; \`offset_seconds\` is relative to the beginning of that scene.

\`\`\`json
{
  "title": "Hindi documentary",
  "scenes": ["पहला दृश्य", "दूसरा दृश्य"],
  "seconds_per_scene": 5,
  "characters": [
    {
      "character_id": "narrator",
      "name": "Narrator",
      "age_group": "adult",
      "gender": "male",
      "role": "documentary narrator"
    }
  ],
  "dialogue_segments": [
    {
      "segment_id": "narration-001",
      "character_id": "narrator",
      "scene_index": 1,
      "text": "यह कहानी एक ऐतिहासिक घटना से शुरू होती है।",
      "emotion": "serious",
      "offset_seconds": 0.25
    }
  ]
}
\`\`\`

The same fields work with the existing storyboard, 2D animation, AI video clip, and mixed image/video timeline render paths. The Voice Director probes actual scene durations, rejects dialogue that crosses a scene boundary, mixes the generated dialogue with any existing narration, then hands that audio track to the existing renderer. The renderer continues to handle source clip audio, music, SFX, subtitles, watermark and final MP4 verification.

Use \`GET /api/voice/profiles\` to inspect which configured profiles are actually installed and which age groups are currently available. A configured profile is not considered installed unless its local Piper executable and model are present.
