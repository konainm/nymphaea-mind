import {
  fetchPractitionerDashboard,
  loginAccount,
  practitionerAddBlock,
  practitionerRemoveBlock,
  practitionerSaveAvailability,
  practitionerSaveProfile,
  practitionerSaveService,
  practitionerUpdateAppointment,
  setupPractitioner,
} from '../api.js';
import {
  el,
  evaluatePasswordStrength,
  formatModality,
  formatSlotDateTime,
  showToast,
  timezoneOptions,
  WEEKDAY_NAMES,
} from '../ui.js';

export function renderPractitionerView(ctx) {
  const { auth, setAuthUser, refreshPractice, onLogout } = ctx;
  const root = el('section', { className: 'section-compact view-practitioner' });
  const container = el('div', { className: 'container' });
  root.appendChild(container);

  const state = {
    activeTab: 'bookings',
    statusFilter: 'upcoming',
    revealedIds: new Set(),
    loading: false,
    dashboard: null,
    error: '',
    authForm: { fullName: 'Nilofer Z.', email: '', password: '' },
    submitting: false,
  };

  async function loadDashboard() {
    if (!auth.user || auth.user.role !== 'practitioner') return;
    state.loading = true;
    state.error = '';
    render();
    try {
      state.dashboard = await fetchPractitionerDashboard();
    } catch (err) {
      state.error = err.message;
    } finally {
      state.loading = false;
      render();
    }
  }

  function renderSetupOrLogin() {
    const isSetup = !auth.practitionerInitialized;

    if (auth.user && auth.user.role !== 'practitioner') {
      return el('div', { className: 'surface-card' }, [
        el('h2', { text: 'Practitioner Access Only' }),
        el('p', {
          text: `You are currently signed in as a client (${auth.user.emailMasked}). Sign out to switch to Nilofer’s practitioner account.`,
        }),
        el('button', {
          type: 'button',
          className: 'btn btn-secondary mt-sm',
          text: 'Sign Out & Switch Account',
          onClick: onLogout,
        }),
      ]);
    }

    const card = el('div', { className: 'surface-card' });
    card.appendChild(
      el('h2', {
        text: isSetup ? 'First-Time Practitioner Setup' : 'Practitioner Sign-In',
      })
    );
    card.appendChild(
      el('p', {
        className: 'mb-md',
        text: isSetup
          ? 'Initialize Nilofer’s private Practitioner Portal account. Once created, first-time setup is permanently locked for security.'
          : 'Sign in with Nilofer’s practitioner credentials to manage bookings, availability, services, and her public bio.',
      })
    );

    if (state.error) {
      card.appendChild(el('div', { className: 'alert alert-error', role: 'alert', text: state.error }));
    }

    const strengthFill = el('div', { className: 'strength-fill' });
    const strengthLabel = el('span', { className: 'form-hint' });
    const updateStrength = (pw) => {
      const info = evaluatePasswordStrength(pw);
      strengthFill.className = info.level ? `strength-fill strength-${info.level}` : 'strength-fill';
      strengthLabel.textContent = info.label;
    };
    updateStrength(state.authForm.password);

    const form = el('form', {
      onSubmit: async (evt) => {
        evt.preventDefault();
        state.error = '';
        state.submitting = true;
        render();
        try {
          const res = isSetup
            ? await setupPractitioner({
                fullName: state.authForm.fullName,
                email: state.authForm.email,
                password: state.authForm.password,
              })
            : await loginAccount({
                email: state.authForm.email,
                password: state.authForm.password,
              });
          state.authForm.password = '';
          setAuthUser(res.user, true);
          if (res.user.role !== 'practitioner') {
            state.error = 'This account does not have practitioner permissions.';
          } else {
            showToast(isSetup ? 'Practitioner portal initialized!' : 'Welcome back, Nilofer.');
            await loadDashboard();
          }
        } catch (err) {
          state.error = err.message;
        } finally {
          state.submitting = false;
          render();
        }
      },
    });

    if (isSetup) {
      form.appendChild(
        el('div', { className: 'form-field' }, [
          el('label', { className: 'form-label', for: 'prac-name', text: 'Practitioner Display Name' }),
          el('input', {
            id: 'prac-name',
            type: 'text',
            className: 'input',
            required: true,
            value: state.authForm.fullName,
            onInput: (e) => { state.authForm.fullName = e.target.value; },
          }),
        ])
      );
    }

    form.appendChild(
      el('div', { className: 'form-field' }, [
        el('label', { className: 'form-label', for: 'prac-email', text: 'Practitioner Email' }),
        el('input', {
          id: 'prac-email',
          type: 'email',
          className: 'input',
          required: true,
          autocomplete: 'email',
          placeholder: 'nilofer@nymphaeamind.com',
          value: state.authForm.email,
          onInput: (e) => { state.authForm.email = e.target.value; },
        }),
      ])
    );

    form.appendChild(
      el('div', { className: 'form-field' }, [
        el('label', {
          className: 'form-label',
          for: 'prac-pw',
          text: isSetup ? 'Create Strong Passphrase (12+ chars)' : 'Passphrase',
        }),
        el('input', {
          id: 'prac-pw',
          type: 'password',
          className: 'input',
          required: true,
          autocomplete: isSetup ? 'new-password' : 'current-password',
          value: state.authForm.password,
          onInput: (e) => {
            state.authForm.password = e.target.value;
            if (isSetup) updateStrength(e.target.value);
          },
        }),
        isSetup ? el('div', { className: 'strength-meter' }, [strengthFill]) : null,
        isSetup ? strengthLabel : null,
      ])
    );

    form.appendChild(
      el('button', {
        type: 'submit',
        className: 'btn btn-primary mt-sm',
        disabled: state.submitting,
        text: state.submitting
          ? 'Please wait…'
          : isSetup
            ? 'Initialize Practitioner Portal'
            : 'Sign In to Practitioner Portal',
      })
    );

    card.appendChild(form);
    return card;
  }

  function renderBookingsTab() {
    const appts = state.dashboard.appointments || [];
    const nowIso = new Date().toISOString();

    const filtered = appts.filter((a) => {
      if (state.statusFilter === 'upcoming') {
        return (a.status === 'confirmed' || a.status === 'pending') && a.slotEndUtc >= nowIso;
      }
      if (state.statusFilter === 'all') return true;
      return a.status === state.statusFilter;
    });

    const wrap = el('div', {});
    wrap.appendChild(
      el('div', { className: 'segmented-control mb-md' }, [
        { k: 'upcoming', label: 'Upcoming' },
        { k: 'all', label: `All (${appts.length})` },
        { k: 'completed', label: 'Completed' },
        { k: 'cancelled', label: 'Cancelled' },
      ].map((f) =>
        el('button', {
          type: 'button',
          className: state.statusFilter === f.k ? 'segmented-btn active' : 'segmented-btn',
          text: f.label,
          onClick: () => {
            state.statusFilter = f.k;
            render();
          },
        })
      ))
    );

    if (!filtered.length) {
      wrap.appendChild(
        el('div', { className: 'surface-card-soft' }, [
          el('p', { text: 'No therapy appointments match this filter yet.' }),
        ])
      );
      return wrap;
    }

    const list = el('div', { className: 'appointment-list' });
    for (const appt of filtered) {
      const pracTz = state.dashboard.settings.timezone || 'America/New_York';
      const formatted = formatSlotDateTime(appt.slotStartUtc, pracTz);
      const revealed = state.revealedIds.has(appt.id);

      let statusVal = appt.status;
      let notesVal = appt.practitionerNotes || '';

      const statusSel = el(
        'select',
        {
          className: 'select',
          'aria-label': `Status for ${appt.referenceCode}`,
          onChange: (e) => { statusVal = e.target.value; },
        },
        ['confirmed', 'pending', 'completed', 'cancelled', 'no_show'].map((s) =>
          el('option', { value: s, text: s.replace('_', ' '), selected: s === appt.status })
        )
      );

      const notesArea = el('textarea', {
        className: 'textarea',
        placeholder: 'Private clinician notes (AES-256 encrypted at rest; never visible to clients)…',
        value: notesVal,
        onInput: (e) => { notesVal = e.target.value; },
      });

      const card = el('article', { className: 'surface-card appointment-card' }, [
        el('div', { className: 'appointment-header' }, [
          el('div', {}, [
            el('div', { className: 'chip-list mb-sm' }, [
              el('span', { className: `badge badge-status-${appt.status}`, text: appt.status.replace('_', ' ') }),
              el('span', { className: 'badge', text: appt.referenceCode }),
              el('span', { className: 'badge badge-accent', text: formatModality(appt.modality) }),
            ]),
            el('h3', {
              text: `${appt.clientName}${appt.pronouns ? ` (${appt.pronouns})` : ''} — ${appt.serviceName}`,
            }),
            el('p', { text: `${formatted.datePart} · ${formatted.timePart} (${pracTz})` }),
          ]),
          el('button', {
            type: 'button',
            className: 'btn btn-ghost btn-sm',
            text: revealed ? 'Mask Contact PII' : 'Reveal Contact',
            onClick: () => {
              if (revealed) state.revealedIds.delete(appt.id);
              else state.revealedIds.add(appt.id);
              render();
            },
          }),
        ]),

        el('div', { className: 'appointment-meta' }, [
          el('span', {
            text: revealed
              ? `Email: ${appt.clientEmail} · Phone: ${appt.clientPhone}`
              : `Email: ${appt.clientEmailMasked} · Phone: ${appt.clientPhoneMasked}`,
          }),
          el('span', { text: `Client TZ: ${appt.clientTimezone}` }),
        ]),

        appt.intakeNotes
          ? el('div', { className: 'notes-box' }, [
              el('strong', { text: 'Client Intake Note: ' }),
              appt.intakeNotes,
            ])
          : null,

        el('div', { className: 'form-grid mt-sm' }, [
          el('div', { className: 'form-field' }, [
            el('label', { className: 'form-label', text: 'Appointment Status' }),
            statusSel,
          ]),
          el('div', { className: 'form-field form-field-full' }, [
            el('label', { className: 'form-label', text: 'Private Clinical Notes (Encrypted)' }),
            notesArea,
          ]),
        ]),

        el('div', { className: 'btn-row' }, [
          el('button', {
            type: 'button',
            className: 'btn btn-primary btn-sm',
            text: 'Save Status & Notes',
            onClick: async () => {
              try {
                await practitionerUpdateAppointment(appt.id, {
                  status: statusVal,
                  practitionerNotes: notesVal,
                });
                showToast(`Updated ${appt.referenceCode}.`);
                await loadDashboard();
              } catch (err) {
                showToast(err.message, 'error');
              }
            },
          }),
          el(
            'a',
            {
              href: `/api/client/appointments/${encodeURIComponent(String(appt.id))}/ics`,
              className: 'btn btn-secondary btn-sm',
              download: `nymphaea-mind-${appt.referenceCode}.ics`,
            },
            ['Download .ics']
          ),
        ]),
      ]);
      list.appendChild(card);
    }

    wrap.appendChild(list);
    return wrap;
  }

  function renderAvailabilityTab() {
    const weekly = state.dashboard.weeklyAvailability.map((d) => ({ ...d }));
    const settings = { ...state.dashboard.settings };

    const form = el('form', {
      className: 'surface-card',
      onSubmit: async (evt) => {
        evt.preventDefault();
        try {
          await practitionerSaveAvailability({
            weeklyAvailability: weekly,
            settings,
          });
          showToast('Availability hours and booking policies saved.');
          await refreshPractice();
          await loadDashboard();
        } catch (err) {
          showToast(err.message, 'error');
        }
      },
    });

    form.appendChild(el('h2', { text: 'Weekly Practice Hours' }));
    form.appendChild(
      el('p', {
        className: 'mb-md',
        text: 'Enable or adjust Nilofer’s available session hours for each day of the week.',
      })
    );

    for (const day of weekly) {
      form.appendChild(
        el('div', { className: 'availability-row' }, [
          el('label', { className: 'checkbox-row' }, [
            el('input', {
              type: 'checkbox',
              checked: Boolean(day.enabled),
              onChange: (e) => { day.enabled = e.target.checked ? 1 : 0; },
            }),
            el('strong', { text: WEEKDAY_NAMES[day.day_of_week] }),
          ]),
          el('input', {
            type: 'time',
            className: 'input',
            value: day.start_time,
            'aria-label': `${WEEKDAY_NAMES[day.day_of_week]} start time`,
            onChange: (e) => { day.start_time = e.target.value; },
          }),
          el('input', {
            type: 'time',
            className: 'input',
            value: day.end_time,
            'aria-label': `${WEEKDAY_NAMES[day.day_of_week]} end time`,
            onChange: (e) => { day.end_time = e.target.value; },
          }),
        ])
      );
    }

    form.appendChild(el('div', { className: 'divider' }));
    form.appendChild(el('h3', { text: 'Scheduling Policies & Buffers' }));

    form.appendChild(
      el('div', { className: 'form-grid mt-sm' }, [
        el('div', { className: 'form-field' }, [
          el('label', { className: 'form-label', text: 'Practice Timezone' }),
          el(
            'select',
            {
              className: 'select',
              onChange: (e) => { settings.timezone = e.target.value; },
            },
            timezoneOptions(settings.timezone).map((tz) =>
              el('option', { value: tz, text: tz, selected: tz === settings.timezone })
            )
          ),
        ]),
        el('div', { className: 'form-field' }, [
          el('label', { className: 'form-label', text: 'Buffer Between Sessions (minutes)' }),
          el('input', {
            type: 'number',
            className: 'input',
            min: '0',
            max: '60',
            value: String(settings.buffer_minutes),
            onInput: (e) => { settings.buffer_minutes = Number(e.target.value); },
          }),
        ]),
        el('div', { className: 'form-field' }, [
          el('label', { className: 'form-label', text: 'Minimum Booking Notice (hours)' }),
          el('input', {
            type: 'number',
            className: 'input',
            min: '0',
            max: '168',
            value: String(settings.min_notice_hours),
            onInput: (e) => { settings.min_notice_hours = Number(e.target.value); },
          }),
        ]),
        el('div', { className: 'form-field' }, [
          el('label', { className: 'form-label', text: 'Max Advance Booking Window (days)' }),
          el('input', {
            type: 'number',
            className: 'input',
            min: '7',
            max: '180',
            value: String(settings.max_advance_days),
            onInput: (e) => { settings.max_advance_days = Number(e.target.value); },
          }),
        ]),
        el('div', { className: 'form-field' }, [
          el('label', { className: 'form-label', text: 'Client Reschedule Notice (hours)' }),
          el('input', {
            type: 'number',
            className: 'input',
            min: '0',
            max: '168',
            value: String(settings.cancellation_notice_hours),
            onInput: (e) => { settings.cancellation_notice_hours = Number(e.target.value); },
          }),
        ]),
        el('div', { className: 'form-field' }, [
          el('label', { className: 'form-label', text: 'Slot Interval (minutes)' }),
          el(
            'select',
            {
              className: 'select',
              onChange: (e) => { settings.slot_interval_minutes = Number(e.target.value); },
            },
            [15, 20, 30, 60].map((v) =>
              el('option', {
                value: String(v),
                text: `Every ${v} minutes`,
                selected: Number(settings.slot_interval_minutes) === v,
              })
            )
          ),
        ]),
      ])
    );

    form.appendChild(
      el('button', { type: 'submit', className: 'btn btn-primary mt-md', text: 'Save Weekly Availability' })
    );
    return form;
  }

  function renderBlocksTab() {
    const blocks = state.dashboard.blockedDates || [];
    let startDate = '';
    let endDate = '';
    let reason = '';

    const wrap = el('div', { className: 'surface-card' });
    wrap.appendChild(el('h2', { text: 'Blocked Dates & Time Off' }));
    wrap.appendChild(
      el('p', {
        className: 'mb-md',
        text: 'Block holidays, conferences, or rest days so clients cannot book during those dates.',
      })
    );

    const addForm = el('form', {
      className: 'form-grid mb-md',
      onSubmit: async (evt) => {
        evt.preventDefault();
        try {
          await practitionerAddBlock({ startDate, endDate: endDate || startDate, reason });
          showToast('Blocked dates added.');
          await loadDashboard();
        } catch (err) {
          showToast(err.message, 'error');
        }
      },
    }, [
      el('div', { className: 'form-field' }, [
        el('label', { className: 'form-label', text: 'Start Date *' }),
        el('input', {
          type: 'date',
          className: 'input',
          required: true,
          onChange: (e) => { startDate = e.target.value; },
        }),
      ]),
      el('div', { className: 'form-field' }, [
        el('label', { className: 'form-label', text: 'End Date (optional, defaults to Start)' }),
        el('input', {
          type: 'date',
          className: 'input',
          onChange: (e) => { endDate = e.target.value; },
        }),
      ]),
      el('div', { className: 'form-field form-field-full' }, [
        el('label', { className: 'form-label', text: 'Reason / Label *' }),
        el('input', {
          type: 'text',
          className: 'input',
          required: true,
          placeholder: 'e.g., Rest week, Clinical training, Holiday',
          onInput: (e) => { reason = e.target.value; },
        }),
      ]),
      el('div', { className: 'form-field form-field-full' }, [
        el('button', { type: 'submit', className: 'btn btn-primary', text: 'Block Selected Dates' }),
      ]),
    ]);
    wrap.appendChild(addForm);

    wrap.appendChild(el('div', { className: 'divider' }));
    wrap.appendChild(el('h3', { text: `Active Blocked Windows (${blocks.length})` }));

    if (!blocks.length) {
      wrap.appendChild(el('p', { className: 'form-hint', text: 'No dates are currently blocked.' }));
    } else {
      for (const blk of blocks) {
        wrap.appendChild(
          el('div', { className: 'block-item' }, [
            el('div', {}, [
              el('strong', {
                text: blk.start_date === blk.end_date ? blk.start_date : `${blk.start_date} → ${blk.end_date}`,
              }),
              el('p', { className: 'form-hint', text: blk.reason }),
            ]),
            el('button', {
              type: 'button',
              className: 'btn btn-danger btn-sm',
              text: 'Remove',
              onClick: async () => {
                try {
                  await practitionerRemoveBlock(blk.id);
                  showToast('Blocked window removed.');
                  await loadDashboard();
                } catch (err) {
                  showToast(err.message, 'error');
                }
              },
            }),
          ])
        );
      }
    }

    return wrap;
  }

  function renderServicesTab() {
    const services = state.dashboard.services || [];
    const wrap = el('div', { className: 'appointment-list' });

    for (const svc of services) {
      const draft = { ...svc };
      const card = el('form', {
        className: 'surface-card',
        onSubmit: async (evt) => {
          evt.preventDefault();
          try {
            await practitionerSaveService(draft);
            showToast(`Saved "${draft.name}".`);
            await refreshPractice();
            await loadDashboard();
          } catch (err) {
            showToast(err.message, 'error');
          }
        },
      }, [
        el('div', { className: 'form-grid' }, [
          el('div', { className: 'form-field' }, [
            el('label', { className: 'form-label', text: 'Session Title' }),
            el('input', {
              type: 'text',
              className: 'input',
              required: true,
              value: draft.name,
              onInput: (e) => { draft.name = e.target.value; },
            }),
          ]),
          el('div', { className: 'form-field' }, [
            el('label', { className: 'form-label', text: 'Fee Display Label' }),
            el('input', {
              type: 'text',
              className: 'input',
              required: true,
              value: draft.fee_display,
              onInput: (e) => { draft.fee_display = e.target.value; },
            }),
          ]),
          el('div', { className: 'form-field' }, [
            el('label', { className: 'form-label', text: 'Duration (minutes)' }),
            el('input', {
              type: 'number',
              className: 'input',
              min: '10',
              max: '180',
              required: true,
              value: String(draft.duration_minutes),
              onInput: (e) => { draft.duration_minutes = Number(e.target.value); },
            }),
          ]),
          el('div', { className: 'form-field' }, [
            el('label', { className: 'form-label', text: 'Options' }),
            el('div', { className: 'btn-row' }, [
              el('label', { className: 'checkbox-row' }, [
                el('input', {
                  type: 'checkbox',
                  checked: Boolean(draft.allows_telehealth),
                  onChange: (e) => { draft.allows_telehealth = e.target.checked; },
                }),
                'Telehealth',
              ]),
              el('label', { className: 'checkbox-row' }, [
                el('input', {
                  type: 'checkbox',
                  checked: Boolean(draft.allows_in_person),
                  onChange: (e) => { draft.allows_in_person = e.target.checked; },
                }),
                'In-Person',
              ]),
              el('label', { className: 'checkbox-row' }, [
                el('input', {
                  type: 'checkbox',
                  checked: Boolean(draft.active),
                  onChange: (e) => { draft.active = e.target.checked; },
                }),
                'Active',
              ]),
            ]),
          ]),
          el('div', { className: 'form-field form-field-full' }, [
            el('label', { className: 'form-label', text: 'Description' }),
            el('textarea', {
              className: 'textarea',
              required: true,
              value: draft.description,
              onInput: (e) => { draft.description = e.target.value; },
            }),
          ]),
        ]),
        el('button', { type: 'submit', className: 'btn btn-primary btn-sm', text: 'Save Service' }),
      ]);
      wrap.appendChild(card);
    }

    const newSvc = {
      name: '',
      duration_minutes: 50,
      fee_display: '',
      description: '',
      allows_telehealth: true,
      allows_in_person: true,
      active: true,
    };

    const addServiceForm = el(
      'form',
      {
        className: 'surface-card-soft',
        onSubmit: async (evt) => {
          evt.preventDefault();
          try {
            await practitionerSaveService(newSvc);
            showToast(`Added "${newSvc.name}".`);
            await refreshPractice();
            await loadDashboard();
          } catch (err) {
            showToast(err.message, 'error');
          }
        },
      },
      [
        el('h3', { text: '+ Add New Therapy Session Type' }),
        el('div', { className: 'form-grid mt-sm' }, [
          el('div', { className: 'form-field' }, [
            el('label', { className: 'form-label', text: 'Session Title *' }),
            el('input', {
              type: 'text',
              className: 'input',
              required: true,
              placeholder: 'e.g., Couples Consultation',
              onInput: (e) => { newSvc.name = e.target.value; },
            }),
          ]),
          el('div', { className: 'form-field' }, [
            el('label', { className: 'form-label', text: 'Fee Display Label *' }),
            el('input', {
              type: 'text',
              className: 'input',
              required: true,
              placeholder: 'e.g., $185 · 60 min',
              onInput: (e) => { newSvc.fee_display = e.target.value; },
            }),
          ]),
          el('div', { className: 'form-field' }, [
            el('label', { className: 'form-label', text: 'Duration (minutes) *' }),
            el('input', {
              type: 'number',
              className: 'input',
              min: '10',
              max: '180',
              required: true,
              value: '50',
              onInput: (e) => { newSvc.duration_minutes = Number(e.target.value); },
            }),
          ]),
          el('div', { className: 'form-field' }, [
            el('label', { className: 'form-label', text: 'Formats' }),
            el('div', { className: 'btn-row' }, [
              el('label', { className: 'checkbox-row' }, [
                el('input', {
                  type: 'checkbox',
                  checked: true,
                  onChange: (e) => { newSvc.allows_telehealth = e.target.checked; },
                }),
                'Telehealth',
              ]),
              el('label', { className: 'checkbox-row' }, [
                el('input', {
                  type: 'checkbox',
                  checked: true,
                  onChange: (e) => { newSvc.allows_in_person = e.target.checked; },
                }),
                'In-Person',
              ]),
            ]),
          ]),
          el('div', { className: 'form-field form-field-full' }, [
            el('label', { className: 'form-label', text: 'Description *' }),
            el('textarea', {
              className: 'textarea',
              required: true,
              placeholder: 'Describe what this session includes…',
              onInput: (e) => { newSvc.description = e.target.value; },
            }),
          ]),
        ]),
        el('button', { type: 'submit', className: 'btn btn-primary btn-sm', text: 'Create Session Type' }),
      ]
    );
    wrap.appendChild(addServiceForm);

    return wrap;
  }

  function renderProfileTab() {
    const p = state.dashboard.profile;
    const draft = {
      practitioner_name: p.practitioner_name || '',
      display_name: p.display_name || '',
      headline: p.headline || '',
      credentials: p.credentials || '',
      location: p.location || '',
      linkedin_url: p.linkedin_url || '',
      philosophy_quote: p.philosophy_quote || '',
      intro_summary: p.intro_summary || '',
      session_fee_note: p.session_fee_note || '',
      bioText: (p.bio_paragraphs || []).join('\n\n'),
      specialtiesText: (p.specialties || []).join(', '),
      languagesText: (p.languages || []).join(', '),
    };

    const form = el('form', {
      className: 'surface-card',
      onSubmit: async (evt) => {
        evt.preventDefault();
        try {
          const bio_paragraphs = draft.bioText
            .split(/\n\s*\n/)
            .map((s) => s.trim())
            .filter(Boolean);
          const specialties = draft.specialtiesText
            .split(',')
            .map((s) => s.trim())
            .filter(Boolean);
          const languages = draft.languagesText
            .split(',')
            .map((s) => s.trim())
            .filter(Boolean);

          await practitionerSaveProfile({
            practitioner_name: draft.practitioner_name,
            display_name: draft.display_name,
            headline: draft.headline,
            credentials: draft.credentials,
            location: draft.location,
            linkedin_url: draft.linkedin_url,
            philosophy_quote: draft.philosophy_quote,
            intro_summary: draft.intro_summary,
            session_fee_note: draft.session_fee_note,
            bio_paragraphs,
            specialties,
            languages,
          });
          showToast('Public profile updated live across Home & Meet Nilofer pages.');
          await refreshPractice();
          await loadDashboard();
        } catch (err) {
          showToast(err.message, 'error');
        }
      },
    });

    form.appendChild(el('h2', { text: 'Edit Nilofer’s Public Profile & Bio' }));
    form.appendChild(
      el('p', {
        className: 'mb-md',
        text:
          'Paste your exact credentials, bio, specialties, or LinkedIn summary here—changes update immediately on the Home and Meet Nilofer pages.',
      })
    );

    const field = (label, key, { full = false, multiline = false, type = 'text' } = {}) => {
      const inputEl = multiline
        ? el('textarea', {
            className: 'textarea',
            value: draft[key],
            onInput: (e) => { draft[key] = e.target.value; },
          })
        : el('input', {
            type,
            className: 'input',
            value: draft[key],
            onInput: (e) => { draft[key] = e.target.value; },
          });
      return el('div', { className: full ? 'form-field form-field-full' : 'form-field' }, [
        el('label', { className: 'form-label', text: label }),
        inputEl,
      ]);
    };

    form.appendChild(
      el('div', { className: 'form-grid' }, [
        field('Full Name (e.g., Nilofer Z.)', 'practitioner_name'),
        field('Short First Name (e.g., Nilofer)', 'display_name'),
        field('Headline', 'headline'),
        field('Credentials / Licenses', 'credentials'),
        field('Practice Location / Format', 'location'),
        field('LinkedIn URL (https://...)', 'linkedin_url', { type: 'url' }),
        field('Languages (comma-separated)', 'languagesText'),
        field('Specialties (comma-separated)', 'specialtiesText'),
        field('Home Page Introduction Summary', 'intro_summary', { full: true, multiline: true }),
        field('Philosophy Quote', 'philosophy_quote', { full: true, multiline: true }),
        field('Meet Nilofer Bio (separate paragraphs with a blank line)', 'bioText', {
          full: true,
          multiline: true,
        }),
        field('Fees & Sliding Scale Note', 'session_fee_note', { full: true, multiline: true }),
      ])
    );

    form.appendChild(
      el('button', { type: 'submit', className: 'btn btn-primary mt-md', text: 'Save Public Profile' })
    );
    return form;
  }

  function render() {
    container.replaceChildren();
    container.appendChild(
      el('div', { className: 'section-header' }, [
        el('span', { className: 'eyebrow', text: 'Practice Management' }),
        el('h1', { text: 'Practitioner Portal' }),
        el('p', {
          className: 'lead',
          text: 'Manage therapy bookings, weekly availability, time off, session offerings, and Nilofer’s public bio.',
        }),
      ])
    );

    if (!auth.user || auth.user.role !== 'practitioner') {
      container.appendChild(renderSetupOrLogin());
      return;
    }

    if (state.loading && !state.dashboard) {
      container.appendChild(el('div', { className: 'surface-card', text: 'Loading practice dashboard…' }));
      return;
    }

    if (state.error) {
      container.appendChild(el('div', { className: 'alert alert-error', role: 'alert', text: state.error }));
    }

    if (!state.dashboard) return;

    const stats = state.dashboard.stats;
    container.appendChild(
      el('div', { className: 'stats-grid' }, [
        el('div', { className: 'surface-card stat-card' }, [
          el('div', { className: 'stat-value', text: String(stats.upcomingSessions) }),
          el('div', { className: 'stat-label', text: 'Upcoming Sessions' }),
        ]),
        el('div', { className: 'surface-card stat-card' }, [
          el('div', { className: 'stat-value', text: String(stats.completedSessions) }),
          el('div', { className: 'stat-label', text: 'Completed Sessions' }),
        ]),
        el('div', { className: 'surface-card stat-card' }, [
          el('div', { className: 'stat-value', text: String(stats.totalClients) }),
          el('div', { className: 'stat-label', text: 'Clients Served' }),
        ]),
        el('div', { className: 'surface-card stat-card' }, [
          el('div', { className: 'stat-value', text: String(stats.totalBookings) }),
          el('div', { className: 'stat-label', text: 'Total Bookings' }),
        ]),
      ])
    );

    const tabs = [
      { id: 'bookings', label: 'Bookings' },
      { id: 'availability', label: 'Weekly Hours & Policies' },
      { id: 'blocks', label: 'Blocked Dates' },
      { id: 'services', label: 'Services & Rates' },
      { id: 'profile', label: 'Edit Nilofer’s Bio' },
    ];
    container.appendChild(
      el(
        'div',
        { className: 'segmented-control mb-md', role: 'tablist' },
        tabs.map((t) =>
          el('button', {
            type: 'button',
            role: 'tab',
            'aria-selected': state.activeTab === t.id ? 'true' : 'false',
            className: state.activeTab === t.id ? 'segmented-btn active' : 'segmented-btn',
            text: t.label,
            onClick: () => {
              state.activeTab = t.id;
              render();
            },
          })
        )
      )
    );

    if (state.activeTab === 'bookings') container.appendChild(renderBookingsTab());
    else if (state.activeTab === 'availability') container.appendChild(renderAvailabilityTab());
    else if (state.activeTab === 'blocks') container.appendChild(renderBlocksTab());
    else if (state.activeTab === 'services') container.appendChild(renderServicesTab());
    else if (state.activeTab === 'profile') container.appendChild(renderProfileTab());
  }

  render();
  if (auth.user && auth.user.role === 'practitioner') {
    loadDashboard();
  }

  return { node: root };
}
