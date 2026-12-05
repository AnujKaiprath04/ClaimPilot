# Prompts

Every LLM prompt lives here as a versioned file, never as an inline string.

Convention (from Phase 2): `<agent>/<name>.v<N>.md`, e.g. `extract/hospital_bill.v1.md`.
A prompt change is a new version file, so eval results in the Model & Eval Center
can be compared per prompt version.
