import {
  bookAppointment,
  bookWithNewAccount,
  fetchDayAvailability,
  fetchMonthAvailability,
  loginAccount,
} from '../api.js';
import {
  buildGoogleCalendarUrl,
  el,
  evaluatePasswordStrength,
  formatModality,
  formatShortDate,
  formatSlotDateTime,
  getBrowserTimezone,
  showToast,
  svgIcon,
  timezoneOptions,
} from '../ui.js';

function getTodayIsoInTz(tz) {
  const parts = new Intl.DateTimeFormat('en-CA', {
    timeZone: tz,
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  }).formatToParts(new Date());
  const y = parts.find((p) => p.type === 'year')?.value;
  const m = parts.find((p) => p.type === 'month')?.value;
  const d = parts.find((p) => p.type === 'day')?.value;
  return `${y}-${m}-${d}`;
}

/**
 * Reusable interactive Monthly Calendar + Daily Time-Slot Picker.
 * Used both on /schedule (Step 2) and inside the Reschedule Modal in /my-sessions.
 */
export function createCalendarSlotPicker({
  serviceId,
  initialTimezone,
  selectedSlotUtc = null,
  excludeAppointmentId = null,
  onSelectSlot,
  onTimezoneChange,
}) {
  let tz = initialTimezone || getBrowserTimezone();
  const todayIso = getTodayIsoInTz(tz);
  const [initY, initM] = todayIso.split('-').map(Number);

  let viewYear = initY;
  let viewMonth = initM;
  let selectedDate = null;
  let currentSlotUtc = selectedSlotUtc;
  let monthData = {};
  let daySlots = [];
  let loadingMonth = false;
  let loadingDay = false;

  const container = el('div', { className: 'calendar-picker-root' });

  // Timezone bar
  const tzSelect = el(
    'select',
    {
      className: 'select',
      'aria-label': 'Select your timezone',
      onChange: (evt) => {
        tz = evt.target.value;
        selectedDate = null;
        currentSlotUtc = null;
        if (onTimezoneChange) onTimezoneChange(tz);
        if (onSelectSlot) onSelectSlot(null);
        loadMonth(true);
      },
    },
    timezoneOptions(tz).map((zone) =>
      el('option', { value: zone, text: zone, selected: zone === tz })
    )
  );

  container.appendChild(
    el('div', { className: 'form-field mb-md' }, [
      el('label', { className: 'form-label', text: 'Your Timezone (all times shown automatically in your local time)' }),
      tzSelect,
    ])
  );

  const shell = el('div', { className: 'calendar-shell' });
  const calBox = el('div', { className: 'calendar-box' });
  const slotsBox = el('div', { className: 'slots-panel' });
  shell.appendChild(calBox);
  shell.appendChild(slotsBox);
  container.appendChild(shell);

  function renderCalendar() {
    calBox.replaceChildren();
    const monthLabel = new Intl.DateTimeFormat('en-US', {
      timeZone: 'UTC',
      month: 'long',
      year: 'numeric',
    }).format(new Date(Date.UTC(viewYear, viewMonth - 1, 15)));

    const nowYm = todayIso.slice(0, 7);
    const curYm = `${viewYear}-${String(viewMonth).padStart(2, '0')}`;

    const header = el('div', { className: 'calendar-header' }, [
      el('button', {
        type: 'button',
        className: 'btn btn-ghost btn-sm',
        text: '← Prev',
        disabled: curYm <= nowYm,
        'aria-label': 'Previous month',
        onClick: () => {
          if (viewMonth === 1) {
            viewYear -= 1;
            viewMonth = 12;
          } else {
            viewMonth -= 1;
          }
          selectedDate = null;
          loadMonth(true);
        },
      }),
      el('span', { className: 'calendar-month-label', text: monthLabel }),
      el('button', {
        type: 'button',
        className: 'btn btn-ghost btn-sm',
        text: 'Next →',
        'aria-label': 'Next month',
        onClick: () => {
          if (viewMonth === 12) {
            viewYear += 1;
            viewMonth = 1;
          } else {
            viewMonth += 1;
          }
          selectedDate = null;
          loadMonth(true);
        },
      }),
    ]);
    calBox.appendChild(header);

    const weekdays = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
    calBox.appendChild(
      el(
        'div',
        { className: 'calendar-weekdays' },
        weekdays.map((w) => el('div', { className: 'calendar-weekday', text: w }))
      )
    );

    const grid = el('div', { className: 'calendar-days' });
    const firstDow = new Date(Date.UTC(viewYear, viewMonth - 1, 1)).getUTCDay();
    const daysInMonth = new Date(Date.UTC(viewYear, viewMonth, 0)).getUTCDate();

    for (let i = 0; i < firstDow; i += 1) {
      grid.appendChild(el('div', { 'aria-hidden': 'true' }));
    }

    const todayLocal = getTodayIsoInTz(tz);
    for (let day = 1; day <= daysInMonth; day += 1) {
      const iso = `${viewYear}-${String(viewMonth).padStart(2, '0')}-${String(day).padStart(2, '0')}`;
      const count = monthData[iso] || 0;
      const isAvail = count > 0;
      const isSelected = selectedDate === iso;
      const isToday = iso === todayLocal;

      const classes = ['calendar-day'];
      if (isAvail) classes.push('available');
      if (isSelected) classes.push('selected');
      if (isToday) classes.push('today');

      const btn = el(
        'button',
        {
          type: 'button',
          className: classes.join(' '),
          disabled: !isAvail,
          'aria-pressed': isSelected ? 'true' : 'false',
          'aria-label': isAvail
            ? `${formatShortDate(iso)}, ${count} open slot${count === 1 ? '' : 's'}`
            : `${formatShortDate(iso)}, no openings`,
          onClick: () => {
            if (!isAvail) return;
            selectedDate = iso;
            renderCalendar();
            loadDay(iso);
          },
        },
        [
          el('span', { text: String(day) }),
          isAvail ? el('span', { className: 'calendar-day-dot', 'aria-hidden': 'true' }) : null,
        ]
      );
      grid.appendChild(btn);
    }

    calBox.appendChild(grid);
    if (loadingMonth) {
      calBox.appendChild(el('p', { className: 'form-hint mt-sm', text: 'Loading live openings…' }));
    } else if (Object.keys(monthData).length === 0) {
      calBox.appendChild(
        el('p', {
          className: 'form-hint mt-sm',
          text: 'No open slots left this month. Try advancing to the next month.',
        })
      );
    }
  }

  function renderSlots() {
    slotsBox.replaceChildren();
    if (!selectedDate) {
      slotsBox.appendChild(el('h3', { text: 'Select a highlighted date' }));
      slotsBox.appendChild(
        el('p', {
          text: 'Dates highlighted in sage have open therapy sessions available with Nilofer.',
        })
      );
      return;
    }

    slotsBox.appendChild(el('h3', { text: formatShortDate(selectedDate) }));
    slotsBox.appendChild(el('p', { className: 'form-hint mb-md', text: `Times shown in ${tz}` }));

    if (loadingDay) {
      slotsBox.appendChild(el('p', { text: 'Loading open times…' }));
      return;
    }

    if (!daySlots.length) {
      slotsBox.appendChild(
        el('p', { text: 'No open time slots remain for this day. Please choose another date.' })
      );
      return;
    }

    const groups = [
      { key: 'morning', label: 'Morning' },
      { key: 'afternoon', label: 'Afternoon' },
      { key: 'evening', label: 'Evening' },
    ];

    for (const grp of groups) {
      const items = daySlots.filter((s) => s.period === grp.key);
      if (!items.length) continue;
      slotsBox.appendChild(
        el('div', { className: 'slot-period-group' }, [
          el('div', { className: 'slot-period-label', text: grp.label }),
          el(
            'div',
            { className: 'slot-grid' },
            items.map((slot) =>
              el('button', {
                type: 'button',
                className: slot.startUtc === currentSlotUtc ? 'slot-btn selected' : 'slot-btn',
                'aria-pressed': slot.startUtc === currentSlotUtc ? 'true' : 'false',
                text: slot.localLabel,
                onClick: () => {
                  currentSlotUtc = slot.startUtc;
                  renderSlots();
                  if (onSelectSlot) onSelectSlot(slot);
                },
              })
            )
          ),
        ])
      );
    }
  }

  async function loadDay(isoDate) {
    loadingDay = true;
    daySlots = [];
    renderSlots();
    try {
      const res = await fetchDayAvailability({
        serviceId,
        date: isoDate,
        tz,
        excludeId: excludeAppointmentId,
      });
      daySlots = res.slots || [];
    } catch (err) {
      showToast(err.message || 'Could not load time slots.', 'error');
    } finally {
      loadingDay = false;
      renderSlots();
    }
  }

  async function loadMonth(autoPickFirst = false) {
    loadingMonth = true;
    renderCalendar();
    try {
      const monthStr = `${viewYear}-${String(viewMonth).padStart(2, '0')}`;
      const res = await fetchMonthAvailability({
        serviceId,
        month: monthStr,
        tz,
        excludeId: excludeAppointmentId,
      });
      monthData = res.availableDays || {};
      if (autoPickFirst) {
        const availableDates = Object.keys(monthData).sort();
        if (availableDates.length > 0) {
          selectedDate = availableDates[0];
          await loadDay(selectedDate);
        } else {
          selectedDate = null;
          daySlots = [];
          renderSlots();
        }
      }
    } catch (err) {
      showToast(err.message || 'Could not load calendar availability.', 'error');
    } finally {
      loadingMonth = false;
      renderCalendar();
    }
  }

  loadMonth(true);

  return {
    node: container,
    getTimezone: () => tz,
  };
}

export function renderScheduleView(ctx) {
  const { practice, auth, navigate, setAuthUser, routeParams = {} } = ctx;
  const services = practice.services || [];
  const scheduling = practice.scheduling || {};
  const profile = practice.profile;

  const initialService =
    services.find((s) => s.id === routeParams.preselectServiceId) || services[0] || null;

  const state = {
    step: 1,
    service: initialService,
    modality: initialService
      ? initialService.allows_telehealth
        ? 'telehealth'
        : 'in_person'
      : 'telehealth',
    timezone: getBrowserTimezone(scheduling.timezone || 'America/New_York'),
    selectedSlot: null,
    authMode: 'register', // 'register' | 'login'
    confirmedAppointment: null,
    form: {
      fullName: auth.user?.fullName || '',
      email: '',
      password: '',
      phone: '',
      pronouns: '',
      intakeNotes: '',
      consentAccepted: false,
    },
    submitting: false,
    error: '',
  };

  const root = el('section', { className: 'section-compact view-schedule' });
  const container = el('div', { className: 'container' });
  root.appendChild(container);

  function render() {
    container.replaceChildren();

    container.appendChild(
      el('div', { className: 'section-header' }, [
        el('span', { className: 'eyebrow', text: 'Online Therapy Scheduling' }),
        el('h1', { text: `Schedule a session with ${profile.display_name}` }),
        el('p', {
          className: 'lead',
          text:
            'Real-time availability, private encrypted intake notes, and instant calendar confirmation.',
        }),
      ])
    );

    // Stepper
    const steps = [
      { n: 1, label: 'Session Type' },
      { n: 2, label: 'Date & Time' },
      { n: 3, label: 'Your Details' },
      { n: 4, label: 'Confirmed' },
    ];
    container.appendChild(
      el(
        'ol',
        { className: 'stepper', 'aria-label': 'Booking progress' },
        steps.map((s) => {
          const cls =
            state.step === s.n
              ? 'step-item active'
              : state.step > s.n
                ? 'step-item done'
                : 'step-item';
          return el('li', { className: cls }, [
            el('span', { className: 'step-num', text: state.step > s.n ? '✓' : String(s.n) }),
            el('span', { text: s.label }),
          ]);
        })
      )
    );

    if (state.step === 4 && state.confirmedAppointment) {
      container.appendChild(renderConfirmationStep());
      return;
    }

    const layout = el('div', { className: 'scheduler-layout' });
    const mainCol = el('div', { className: 'surface-card' });
    const sidebar = renderSummarySidebar();

    if (state.step === 1) {
      renderStep1(mainCol);
    } else if (state.step === 2) {
      renderStep2(mainCol);
    } else if (state.step === 3) {
      renderStep3(mainCol);
    }

    layout.appendChild(mainCol);
    layout.appendChild(sidebar);
    container.appendChild(layout);
  }

  function renderSummarySidebar() {
    const formatted = state.selectedSlot
      ? formatSlotDateTime(state.selectedSlot.startUtc, state.timezone)
      : null;

    return el('aside', { className: 'surface-card-soft summary-sidebar', 'aria-label': 'Booking summary' }, [
      el('h3', { text: 'Session Summary' }),
      el('p', { className: 'form-hint', text: `With ${profile.practitioner_name} · ${profile.practice_name}` }),
      el('div', { className: 'summary-list' }, [
        el('div', { className: 'summary-row' }, [
          el('span', { className: 'summary-label', text: 'Session Type' }),
          el('span', {
            className: 'summary-value',
            text: state.service ? `${state.service.name} (${state.service.duration_minutes} min)` : 'Not selected',
          }),
        ]),
        el('div', { className: 'summary-row' }, [
          el('span', { className: 'summary-label', text: 'Fee' }),
          el('span', { className: 'summary-value', text: state.service?.fee_display || '—' }),
        ]),
        el('div', { className: 'summary-row' }, [
          el('span', { className: 'summary-label', text: 'Format' }),
          el('span', { className: 'summary-value', text: formatModality(state.modality) }),
        ]),
        el('div', { className: 'summary-row' }, [
          el('span', { className: 'summary-label', text: 'Date & Time' }),
          el('span', {
            className: 'summary-value',
            text: formatted ? formatted.full : 'Choose in Step 2',
          }),
        ]),
        el('div', { className: 'summary-row' }, [
          el('span', { className: 'summary-label', text: 'Timezone' }),
          el('span', { className: 'summary-value', text: state.timezone }),
        ]),
      ]),
      el('p', {
        className: 'form-hint',
        text: `Free online rescheduling up to ${scheduling.cancellationNoticeHours ?? 24} hours before your session.`,
      }),
    ]);
  }

  function renderStep1(col) {
    col.appendChild(el('h2', { text: '1. Choose your therapy session' }));
    col.appendChild(
      el('p', {
        className: 'mb-md',
        text: 'Select the appointment length and format that feels right for you.',
      })
    );

    const list = el('div', { className: 'grid-2 mb-md' });
    for (const svc of services) {
      const selected = state.service && state.service.id === svc.id;
      const card = el(
        'button',
        {
          type: 'button',
          className: selected
            ? 'surface-card service-card service-card-selectable selected'
            : 'surface-card service-card service-card-selectable',
          'aria-pressed': selected ? 'true' : 'false',
          onClick: () => {
            state.service = svc;
            state.selectedSlot = null;
            if (state.modality === 'telehealth' && !svc.allows_telehealth) {
              state.modality = 'in_person';
            } else if (state.modality === 'in_person' && !svc.allows_in_person) {
              state.modality = 'telehealth';
            }
            render();
          },
        },
        [
          el('div', {}, [
            el('div', { className: 'service-meta-row mb-sm' }, [
              el('span', { className: 'badge badge-accent', text: `${svc.duration_minutes} min` }),
              el('span', { className: 'service-fee', text: svc.fee_display }),
            ]),
            el('h3', { text: svc.name }),
            el('p', { text: svc.description }),
          ]),
        ]
      );
      list.appendChild(card);
    }
    col.appendChild(list);

    if (state.service) {
      col.appendChild(el('h3', { text: 'Preferred Format' }));
      const modControls = el('div', { className: 'segmented-control mb-md', role: 'group', 'aria-label': 'Session format' });
      if (state.service.allows_telehealth) {
        modControls.appendChild(
          el('button', {
            type: 'button',
            className: state.modality === 'telehealth' ? 'segmented-btn active' : 'segmented-btn',
            text: 'Telehealth Video',
            onClick: () => {
              state.modality = 'telehealth';
              render();
            },
          })
        );
      }
      if (state.service.allows_in_person) {
        modControls.appendChild(
          el('button', {
            type: 'button',
            className: state.modality === 'in_person' ? 'segmented-btn active' : 'segmented-btn',
            text: 'In-Person Office',
            onClick: () => {
              state.modality = 'in_person';
              render();
            },
          })
        );
      }
      col.appendChild(modControls);
    }

    col.appendChild(
      el('div', { className: 'btn-row btn-row-between mt-md' }, [
        el('span', { className: 'form-hint', text: 'Next: pick a live date and time' }),
        el('button', {
          type: 'button',
          className: 'btn btn-primary',
          disabled: !state.service,
          text: 'Continue to Date & Time →',
          onClick: () => {
            state.step = 2;
            render();
          },
        }),
      ])
    );
  }

  function renderStep2(col) {
    col.appendChild(el('h2', { text: '2. Select a date & time' }));
    col.appendChild(
      el('p', {
        className: 'mb-md',
        text: `Showing open times for ${state.service.name} (${state.service.duration_minutes} min).`,
      })
    );

    const continueBtn = el('button', {
      type: 'button',
      className: 'btn btn-primary',
      disabled: !state.selectedSlot,
      text: 'Continue to Your Details →',
      onClick: () => {
        state.error = '';
        state.step = 3;
        render();
      },
    });

    const picker = createCalendarSlotPicker({
      serviceId: state.service.id,
      initialTimezone: state.timezone,
      selectedSlotUtc: state.selectedSlot?.startUtc || null,
      onTimezoneChange: (newTz) => {
        state.timezone = newTz;
        state.selectedSlot = null;
        continueBtn.disabled = true;
      },
      onSelectSlot: (slot) => {
        state.selectedSlot = slot;
        continueBtn.disabled = !slot;
        // Update sidebar text without wiping picker DOM
        const sidebarSlotEl = container.querySelector('.summary-sidebar .summary-row:nth-child(4) .summary-value');
        if (sidebarSlotEl && slot) {
          sidebarSlotEl.textContent = formatSlotDateTime(slot.startUtc, state.timezone).full;
        }
      },
    });
    col.appendChild(picker.node);

    col.appendChild(
      el('div', { className: 'btn-row btn-row-between mt-lg' }, [
        el('button', {
          type: 'button',
          className: 'btn btn-secondary',
          text: '← Back to Session Type',
          onClick: () => {
            state.step = 1;
            render();
          },
        }),
        continueBtn,
      ])
    );
  }

  function renderStep3(col) {
    col.appendChild(el('h2', { text: '3. Your details & confirmation' }));

    if (state.error) {
      col.appendChild(el('div', { className: 'alert alert-error', role: 'alert', text: state.error }));
    }

    if (auth.user) {
      col.appendChild(
        el('div', { className: 'alert alert-info' }, [
          el('strong', { text: `Signed in as ${auth.user.fullName}` }),
          ` (${auth.user.emailMasked}). Your appointment will be linked directly to your private My Sessions portal.`,
        ])
      );
      if (!state.form.fullName) state.form.fullName = auth.user.fullName;
      col.appendChild(renderBookingDetailsForm(false));
      return;
    }

    // Unauthenticated visitor: toggle New Client (1-step account + book) vs Returning Client Sign-In
    const toggle = el('div', { className: 'segmented-control mb-md' }, [
      el('button', {
        type: 'button',
        className: state.authMode === 'register' ? 'segmented-btn active' : 'segmented-btn',
        text: 'New Client (Create Account & Book)',
        onClick: () => {
          state.authMode = 'register';
          state.error = '';
          render();
        },
      }),
      el('button', {
        type: 'button',
        className: state.authMode === 'login' ? 'segmented-btn active' : 'segmented-btn',
        text: 'Returning Client (Sign In)',
        onClick: () => {
          state.authMode = 'login';
          state.error = '';
          render();
        },
      }),
    ]);
    col.appendChild(toggle);

    if (state.authMode === 'login') {
      const loginForm = el('form', {
        onSubmit: async (evt) => {
          evt.preventDefault();
          state.error = '';
          state.submitting = true;
          render();
          try {
            const res = await loginAccount({
              email: state.form.email,
              password: state.form.password,
            });
            state.form.password = '';
            setAuthUser(res.user);
            state.form.fullName = res.user.fullName;
            showToast('Welcome back. Ready to confirm your session.');
          } catch (err) {
            state.error = err.message;
          } finally {
            state.submitting = false;
            render();
          }
        },
      });

      loginForm.appendChild(
        el('div', { className: 'form-grid' }, [
          el('div', { className: 'form-field' }, [
            el('label', { className: 'form-label', for: 'sched-login-email', text: 'Email Address' }),
            el('input', {
              id: 'sched-login-email',
              type: 'email',
              className: 'input',
              required: true,
              autocomplete: 'email',
              value: state.form.email,
              onInput: (e) => { state.form.email = e.target.value; },
            }),
          ]),
          el('div', { className: 'form-field' }, [
            el('label', { className: 'form-label', for: 'sched-login-pw', text: 'Passphrase' }),
            el('input', {
              id: 'sched-login-pw',
              type: 'password',
              className: 'input',
              required: true,
              autocomplete: 'current-password',
              value: state.form.password,
              onInput: (e) => { state.form.password = e.target.value; },
            }),
          ]),
        ])
      );

      loginForm.appendChild(
        el('div', { className: 'btn-row btn-row-between mt-md' }, [
          el('button', {
            type: 'button',
            className: 'btn btn-secondary',
            text: '← Back to Date & Time',
            onClick: () => { state.step = 2; render(); },
          }),
          el('button', {
            type: 'submit',
            className: 'btn btn-primary',
            disabled: state.submitting,
            text: state.submitting ? 'Signing In…' : 'Sign In & Continue',
          }),
        ])
      );
      col.appendChild(loginForm);
      return;
    }

    col.appendChild(
      el('p', {
        className: 'form-hint mb-md',
        text:
          'Creating a private Client Portal account lets you safely view, reschedule, or cancel your session anytime. Your notes and phone number are encrypted at rest.',
      })
    );
    col.appendChild(renderBookingDetailsForm(true));
  }

  function renderBookingDetailsForm(includeAccountCreation) {
    const strengthFill = el('div', { className: 'strength-fill' });
    const strengthLabel = el('span', { className: 'form-hint' });

    const updateStrength = (pw) => {
      const info = evaluatePasswordStrength(pw);
      strengthFill.className = info.level ? `strength-fill strength-${info.level}` : 'strength-fill';
      strengthLabel.textContent = info.label;
    };
    updateStrength(state.form.password);

    const form = el('form', {
      onSubmit: async (evt) => {
        evt.preventDefault();
        state.error = '';
        state.submitting = true;
        render();

        const payload = {
          serviceId: state.service.id,
          modality: state.modality,
          slotStartUtc: state.selectedSlot.startUtc,
          clientTimezone: state.timezone,
          fullName: state.form.fullName,
          phone: state.form.phone,
          pronouns: state.form.pronouns,
          intakeNotes: state.form.intakeNotes,
          consentAccepted: state.form.consentAccepted,
        };

        try {
          let res;
          if (includeAccountCreation) {
            res = await bookWithNewAccount({
              ...payload,
              email: state.form.email,
              password: state.form.password,
            });
            state.form.password = '';
            if (res.user) setAuthUser(res.user);
          } else {
            res = await bookAppointment(payload);
          }
          state.confirmedAppointment = res.appointment;
          state.step = 4;
          showToast('Your therapy session is confirmed.');
        } catch (err) {
          state.error = err.message;
        } finally {
          state.submitting = false;
          render();
        }
      },
    });

    const fields = [
      el('div', { className: 'form-field' }, [
        el('label', { className: 'form-label', for: 'book-name', text: 'Full Name *' }),
        el('input', {
          id: 'book-name',
          type: 'text',
          className: 'input',
          required: true,
          maxlength: '100',
          autocomplete: 'name',
          value: state.form.fullName,
          onInput: (e) => { state.form.fullName = e.target.value; },
        }),
      ]),
      el('div', { className: 'form-field' }, [
        el('label', { className: 'form-label', for: 'book-phone', text: 'Phone Number * (encrypted at rest)' }),
        el('input', {
          id: 'book-phone',
          type: 'tel',
          className: 'input',
          required: true,
          placeholder: '(555) 234-5678',
          autocomplete: 'tel',
          value: state.form.phone,
          onInput: (e) => { state.form.phone = e.target.value; },
        }),
      ]),
    ];

    if (includeAccountCreation) {
      fields.push(
        el('div', { className: 'form-field' }, [
          el('label', { className: 'form-label', for: 'book-email', text: 'Email Address *' }),
          el('input', {
            id: 'book-email',
            type: 'email',
            className: 'input',
            required: true,
            autocomplete: 'email',
            value: state.form.email,
            onInput: (e) => { state.form.email = e.target.value; },
          }),
        ]),
        el('div', { className: 'form-field' }, [
          el('label', { className: 'form-label', for: 'book-pw', text: 'Create Private Portal Passphrase * (12+ chars)' }),
          el('input', {
            id: 'book-pw',
            type: 'password',
            className: 'input',
            required: true,
            minlength: '12',
            maxlength: '128',
            autocomplete: 'new-password',
            value: state.form.password,
            onInput: (e) => {
              state.form.password = e.target.value;
              updateStrength(e.target.value);
            },
          }),
          el('div', { className: 'strength-meter' }, [strengthFill]),
          strengthLabel,
        ])
      );
    }

    fields.push(
      el('div', { className: 'form-field' }, [
        el('label', { className: 'form-label', for: 'book-pronouns', text: 'Pronouns (optional)' }),
        el('input', {
          id: 'book-pronouns',
          type: 'text',
          className: 'input',
          maxlength: '40',
          placeholder: 'e.g., she/her, he/him, they/them',
          value: state.form.pronouns,
          onInput: (e) => { state.form.pronouns = e.target.value; },
        }),
      ]),
      el('div', { className: 'form-field form-field-full' }, [
        el('label', {
          className: 'form-label',
          for: 'book-notes',
          text: `What brings you to therapy? (optional · AES-256 encrypted, shared only with ${profile.display_name})`,
        }),
        el('textarea', {
          id: 'book-notes',
          className: 'textarea',
          maxlength: '1500',
          placeholder: 'Share a few lines if you wish—or simply leave blank and talk live during our session.',
          value: state.form.intakeNotes,
          onInput: (e) => { state.form.intakeNotes = e.target.value; },
        }),
      ]),
      el('div', { className: 'form-field form-field-full' }, [
        el('label', { className: 'checkbox-row' }, [
          el('input', {
            type: 'checkbox',
            required: true,
            checked: state.form.consentAccepted,
            onChange: (e) => { state.form.consentAccepted = e.target.checked; },
          }),
          el('span', {
            text: `I understand Nymphaea Mind online scheduling is for non-emergency therapy appointments, and I agree to the ${scheduling.cancellationNoticeHours ?? 24}-hour rescheduling notice policy.`,
          }),
        ]),
      ])
    );

    form.appendChild(el('div', { className: 'form-grid' }, fields));
    form.appendChild(
      el('div', { className: 'btn-row btn-row-between mt-md' }, [
        el('button', {
          type: 'button',
          className: 'btn btn-secondary',
          text: '← Back to Date & Time',
          onClick: () => {
            state.step = 2;
            render();
          },
        }),
        el('button', {
          type: 'submit',
          className: 'btn btn-primary btn-lg',
          disabled: state.submitting,
          text: state.submitting ? 'Confirming Session…' : 'Confirm Therapy Session',
        }),
      ])
    );

    return form;
  }

  function renderConfirmationStep() {
    const appt = state.confirmedAppointment;
    const formatted = formatSlotDateTime(appt.slotStartUtc, appt.clientTimezone);

    return el('div', { className: 'surface-card confirmation-card' }, [
      el('div', { className: 'confirm-icon-circle' }, [svgIcon('check', 30)]),
      el('h2', { text: 'Your therapy session is confirmed' }),
      el('p', {
        className: 'lead',
        text: `Thank you for taking this step. ${profile.display_name} looks forward to meeting with you.`,
      }),
      el('div', { className: 'ref-code-pill', text: `Ref: ${appt.referenceCode}` }),

      el('div', { className: 'surface-card-soft mb-md' }, [
        el('p', {}, [el('strong', { text: appt.serviceName }), ` (${appt.durationMinutes} min · ${appt.feeDisplay})`]),
        el('p', {}, [el('strong', { text: formatted.datePart }), ` · ${formatted.timePart}`]),
        el('p', { text: `Format: ${formatModality(appt.modality)} · Timezone: ${appt.clientTimezone}` }),
      ]),

      el('div', { className: 'btn-row btn-row-center mb-md' }, [
        el(
          'a',
          {
            href: `/api/client/appointments/${encodeURIComponent(String(appt.id))}/ics`,
            className: 'btn btn-primary',
            download: `nymphaea-mind-${appt.referenceCode}.ics`,
          },
          [svgIcon('calendar', 16), ' Download .ics Calendar Invite']
        ),
        el(
          'a',
          {
            href: buildGoogleCalendarUrl(appt, profile.display_name),
            target: '_blank',
            rel: 'noopener noreferrer',
            className: 'btn btn-secondary',
          },
          ['Add to Google Calendar ', svgIcon('external', 15)]
        ),
      ]),

      el('div', { className: 'btn-row btn-row-center' }, [
        el('button', {
          type: 'button',
          className: 'btn btn-ghost',
          text: 'View in My Sessions',
          onClick: () => navigate('/my-sessions'),
        }),
        el('button', {
          type: 'button',
          className: 'btn btn-ghost',
          text: 'Try a Calming Breathing Exercise',
          onClick: () => navigate('/mindfulness'),
        }),
      ]),
    ]);
  }

  render();
  return { node: root };
}
