import { el, showToast } from '../ui.js';

const BREATH_PATTERNS = {
  box: {
    name: 'Box Breathing (4–4–4–4)',
    subtitle: 'Steady nervous-system balance before or between therapy sessions.',
    phases: [
      { label: 'Inhale', seconds: 4, cls: 'phase-inhale' },
      { label: 'Hold', seconds: 4, cls: 'phase-hold' },
      { label: 'Exhale', seconds: 4, cls: 'phase-exhale' },
      { label: 'Rest', seconds: 4, cls: 'phase-exhale' },
    ],
  },
  relax: {
    name: '4–7–8 Calming Breath',
    subtitle: 'Lengthened exhale to soften racing thoughts and evening tension.',
    phases: [
      { label: 'Inhale', seconds: 4, cls: 'phase-inhale' },
      { label: 'Hold', seconds: 7, cls: 'phase-hold' },
      { label: 'Exhale', seconds: 8, cls: 'phase-exhale' },
    ],
  },
  coherent: {
    name: 'Coherent Breath (5–5)',
    subtitle: 'Smooth, continuous rhythm to invite quiet focus.',
    phases: [
      { label: 'Inhale', seconds: 5, cls: 'phase-inhale' },
      { label: 'Exhale', seconds: 5, cls: 'phase-exhale' },
    ],
  },
};

const GROUNDING_STEPS = [
  { num: '5', sense: 'See', prompt: 'Name five quiet details you can see around the room.' },
  { num: '4', sense: 'Feel', prompt: 'Notice four physical sensations (chair, feet on floor, fabric, air).' },
  { num: '3', sense: 'Hear', prompt: 'Listen for three subtle sounds near or far.' },
  { num: '2', sense: 'Smell', prompt: 'Notice two gentle scents in your space.' },
  { num: '1', sense: 'Taste / Anchor', prompt: 'Take one slow sip of water or name one kind truth about yourself.' },
];

const MOODS = ['Grounded', 'Calm', 'Reflective', 'Anxious', 'Stretched Thin'];
const LOCAL_JOURNAL_KEY = 'nymphaea_local_reflections_v1';

function playSingingBowlChime(audioCtxRef) {
  try {
    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    if (!AudioCtx) return;
    if (!audioCtxRef.ctx) audioCtxRef.ctx = new AudioCtx();
    const ctx = audioCtxRef.ctx;
    if (ctx.state === 'suspended') ctx.resume();

    const now = ctx.currentTime;
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();
    osc.type = 'sine';
    osc.frequency.setValueAtTime(432, now);
    gain.gain.setValueAtTime(0.001, now);
    gain.gain.exponentialRampToValueAtTime(0.08, now + 0.08);
    gain.gain.exponentialRampToValueAtTime(0.0008, now + 1.6);

    osc.connect(gain);
    gain.connect(ctx.destination);
    osc.start(now);
    osc.stop(now + 1.65);
  } catch {
    // Audio playback blocked or unavailable — silently ignore
  }
}

function loadLocalReflections() {
  try {
    const raw = window.localStorage.getItem(LOCAL_JOURNAL_KEY);
    const parsed = raw ? JSON.parse(raw) : [];
    return Array.isArray(parsed) ? parsed.slice(0, 20) : [];
  } catch {
    return [];
  }
}

function saveLocalReflections(list) {
  try {
    window.localStorage.setItem(LOCAL_JOURNAL_KEY, JSON.stringify(list.slice(0, 20)));
  } catch {
    // Storage quota or restricted mode
  }
}

export function renderMindfulnessView(ctx) {
  const { navigate, practice } = ctx;
  const root = el('section', { className: 'section-compact view-mindfulness' });
  const container = el('div', { className: 'container' });
  root.appendChild(container);

  let selectedPatternKey = 'box';
  let running = false;
  let soundEnabled = false;
  let phaseIndex = 0;
  let secondsLeft = BREATH_PATTERNS.box.phases[0].seconds;
  let completedCycles = 0;
  let timerId = null;
  const audioCtxRef = { ctx: null };

  const checkedGrounding = new Set();
  let selectedMood = 'Grounded';
  let reflectionText = '';
  let reflections = loadLocalReflections();

  const orbWrap = el('div', { className: 'breathing-orb-wrap' }, [
    el('div', { className: 'breathing-ring outer', 'aria-hidden': 'true' }),
    el('div', { className: 'breathing-ring', 'aria-hidden': 'true' }),
    el('div', { className: 'breathing-orb-core' }, []),
  ]);
  const orbCore = orbWrap.querySelector('.breathing-orb-core');
  const phaseLabelEl = el('div', { className: 'breathing-phase-label', text: 'Ready' });
  const countdownEl = el('div', { className: 'breathing-countdown', text: '4s' });
  const cyclesEl = el('p', { className: 'form-hint', text: 'Completed cycles: 0' });
  orbCore.appendChild(phaseLabelEl);
  orbCore.appendChild(countdownEl);

  const startStopBtn = el('button', {
    type: 'button',
    className: 'btn btn-primary',
    text: 'Begin Breathing',
    onClick: () => {
      if (running) stopBreathing();
      else startBreathing();
    },
  });

  function updateOrbVisual() {
    const pattern = BREATH_PATTERNS[selectedPatternKey];
    const phase = pattern.phases[phaseIndex];
    orbWrap.className = running ? `breathing-orb-wrap ${phase.cls}` : 'breathing-orb-wrap';
    phaseLabelEl.textContent = running ? phase.label : 'Ready';
    countdownEl.textContent = `${secondsLeft}s`;
    cyclesEl.textContent = `Completed cycles: ${completedCycles}`;
    startStopBtn.textContent = running ? 'Pause' : 'Begin Breathing';
  }

  function startBreathing() {
    const pattern = BREATH_PATTERNS[selectedPatternKey];
    running = true;
    secondsLeft = pattern.phases[phaseIndex].seconds;
    if (soundEnabled) playSingingBowlChime(audioCtxRef);
    updateOrbVisual();

    timerId = window.setInterval(() => {
      secondsLeft -= 1;
      if (secondsLeft <= 0) {
        phaseIndex += 1;
        if (phaseIndex >= pattern.phases.length) {
          phaseIndex = 0;
          completedCycles += 1;
        }
        secondsLeft = pattern.phases[phaseIndex].seconds;
        if (soundEnabled) playSingingBowlChime(audioCtxRef);
      }
      updateOrbVisual();
    }, 1000);
  }

  function stopBreathing() {
    running = false;
    if (timerId !== null) {
      window.clearInterval(timerId);
      timerId = null;
    }
    updateOrbVisual();
  }

  function resetBreathing() {
    stopBreathing();
    phaseIndex = 0;
    completedCycles = 0;
    secondsLeft = BREATH_PATTERNS[selectedPatternKey].phases[0].seconds;
    updateOrbVisual();
  }

  // ---- Header ----
  container.appendChild(
    el('div', { className: 'section-header' }, [
      el('span', { className: 'eyebrow', text: 'Between-Session Extras' }),
      el('h1', { text: 'Mindfulness & Grounding Extras' }),
      el('p', {
        className: 'lead',
        text: `Optional calming practices offered as supportive extras alongside therapy with ${practice.profile.display_name}. Looking to book a session? `,
      }),
      el('button', {
        type: 'button',
        className: 'btn btn-primary btn-sm mt-sm',
        text: 'Go to Therapy Scheduling →',
        onClick: () => navigate('/schedule'),
      }),
    ])
  );

  // ---- Guided Breathing Card ----
  const patternSubtitle = el('p', {
    className: 'form-hint',
    text: BREATH_PATTERNS[selectedPatternKey].subtitle,
  });

  const patternButtons = Object.entries(BREATH_PATTERNS).map(([key, cfg]) =>
    el('button', {
      type: 'button',
      className: key === selectedPatternKey ? 'segmented-btn active' : 'segmented-btn',
      text: cfg.name,
      onClick: (e) => {
        selectedPatternKey = key;
        patternSubtitle.textContent = cfg.subtitle;
        for (const sib of e.currentTarget.parentElement.children) {
          sib.classList.remove('active');
        }
        e.currentTarget.classList.add('active');
        resetBreathing();
      },
    })
  );

  container.appendChild(
    el('div', { className: 'surface-card mb-md' }, [
      el('h2', { text: 'Guided Breathing Studio' }),
      el('div', { className: 'segmented-control mb-sm' }, patternButtons),
      patternSubtitle,
      el('div', { className: 'breathing-stage' }, [
        orbWrap,
        cyclesEl,
        el('div', { className: 'btn-row btn-row-center' }, [
          startStopBtn,
          el('button', {
            type: 'button',
            className: 'btn btn-secondary',
            text: 'Reset',
            onClick: resetBreathing,
          }),
          el('label', { className: 'checkbox-row' }, [
            el('input', {
              type: 'checkbox',
              checked: soundEnabled,
              onChange: (e) => { soundEnabled = e.target.checked; },
            }),
            'Soft chime on phase change',
          ]),
        ]),
      ]),
    ])
  );

  // ---- 5-4-3-2-1 Grounding ----
  const groundingGrid = el('div', { className: 'grounding-grid mt-md' });
  function renderGrounding() {
    groundingGrid.replaceChildren();
    for (const step of GROUNDING_STEPS) {
      const done = checkedGrounding.has(step.num);
      groundingGrid.appendChild(
        el(
          'button',
          {
            type: 'button',
            className: done ? 'grounding-card checked' : 'grounding-card',
            'aria-pressed': done ? 'true' : 'false',
            onClick: () => {
              if (done) checkedGrounding.delete(step.num);
              else checkedGrounding.add(step.num);
              renderGrounding();
            },
          },
          [
            el('div', { className: 'grounding-num', text: step.num }),
            el('h4', { text: `${step.sense}${done ? ' ✓' : ''}` }),
            el('p', { className: 'form-hint', text: step.prompt }),
          ]
        )
      );
    }
  }
  renderGrounding();

  container.appendChild(
    el('div', { className: 'surface-card-soft mb-md' }, [
      el('div', { className: 'btn-row btn-row-between' }, [
        el('div', {}, [
          el('h2', { text: '5–4–3–2–1 Sensory Grounding' }),
          el('p', { text: 'Tap each card gently as you notice your surroundings in the present moment.' }),
        ]),
        el('button', {
          type: 'button',
          className: 'btn btn-ghost btn-sm',
          text: 'Clear checks',
          onClick: () => {
            checkedGrounding.clear();
            renderGrounding();
          },
        }),
      ]),
      groundingGrid,
    ])
  );

  // ---- Local-Only Pre-Session Check-In ----
  const reflectionListEl = el('div', { className: 'appointment-list mt-md' });
  function renderReflections() {
    reflectionListEl.replaceChildren();
    if (!reflections.length) {
      reflectionListEl.appendChild(
        el('p', {
          className: 'form-hint',
          text: 'Your private notes appear here (saved only inside this browser—never sent to any server).',
        })
      );
      return;
    }
    for (const item of reflections) {
      reflectionListEl.appendChild(
        el('div', { className: 'notes-box' }, [
          el('div', { className: 'btn-row btn-row-between mb-sm' }, [
            el('span', { className: 'badge badge-accent', text: item.mood }),
            el('span', { className: 'form-hint', text: item.createdAt }),
          ]),
          el('p', { text: item.text }),
        ])
      );
    }
  }
  renderReflections();

  const moodPicker = el('div', { className: 'mood-picker' });
  function renderMoodPicker() {
    moodPicker.replaceChildren();
    for (const mood of MOODS) {
      moodPicker.appendChild(
        el('button', {
          type: 'button',
          className: mood === selectedMood ? 'mood-btn selected' : 'mood-btn',
          text: mood,
          onClick: () => {
            selectedMood = mood;
            renderMoodPicker();
          },
        })
      );
    }
  }
  renderMoodPicker();

  const noteInput = el('textarea', {
    id: 'local-reflection-input',
    className: 'textarea',
    maxlength: '800',
    placeholder: 'Optional note you might want to bring into your next session with Nilofer…',
    onInput: (e) => { reflectionText = e.target.value; },
  });

  container.appendChild(
    el('div', { className: 'surface-card' }, [
      el('h2', { text: 'Private Pre-Session Reflection (Device-Only)' }),
      el('p', {
        className: 'form-hint mb-md',
        text: 'Stored strictly on your own device using local browser storage—never transmitted over the network.',
      }),
      moodPicker,
      el('div', { className: 'form-field' }, [
        el('label', { className: 'form-label', for: 'local-reflection-input', text: 'What is present for you today?' }),
        noteInput,
      ]),
      el('div', { className: 'btn-row' }, [
        el('button', {
          type: 'button',
          className: 'btn btn-primary btn-sm',
          text: 'Save Local Note',
          onClick: () => {
            const trimmed = reflectionText.trim();
            if (!trimmed) {
              showToast('Write a short reflection before saving.', 'error');
              return;
            }
            reflections.unshift({
              mood: selectedMood,
              text: trimmed,
              createdAt: new Date().toLocaleString(),
            });
            reflections = reflections.slice(0, 20);
            saveLocalReflections(reflections);
            reflectionText = '';
            noteInput.value = '';
            renderReflections();
            showToast('Saved privately on this device.');
          },
        }),
        el('button', {
          type: 'button',
          className: 'btn btn-ghost btn-sm',
          text: 'Clear All Local Notes',
          onClick: () => {
            reflections = [];
            saveLocalReflections([]);
            renderReflections();
            showToast('Local reflection notes cleared.');
          },
        }),
      ]),
      reflectionListEl,
    ])
  );

  return {
    node: root,
    cleanup: () => {
      stopBreathing();
      if (audioCtxRef.ctx) {
        audioCtxRef.ctx.close().catch(() => {});
      }
    },
  };
}
