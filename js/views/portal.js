import {
  cancelAppointment,
  fetchClientAppointments,
  loginAccount,
  registerClient,
  rescheduleAppointment,
} from '../api.js';
import {
  buildGoogleCalendarUrl,
  closeModal,
  el,
  evaluatePasswordStrength,
  formatGoogleSyncStatus,
  formatModality,
  formatPaymentStatus,
  formatSlotDateTime,
  openModal,
  safeHttpsUrl,
  showToast,
  svgIcon,
} from '../ui.js';
import { createCalendarSlotPicker } from './schedule.js';

export function renderPortalView(ctx) {
  const { auth, practice, navigate, setAuthUser } = ctx;
  const profile = practice.profile;
  const root = el('section', { className: 'section-compact view-portal' });
  const container = el('div', { className: 'container' });
  root.appendChild(container);

  const state = {
    authTab: 'login',
    loading: false,
    appointments: [],
    error: '',
    form: { fullName: '', email: '', password: '' },
    submitting: false,
  };

  async function loadAppointments() {
    if (!auth.user) return;
    state.loading = true;
    render();
    try {
      const res = await fetchClientAppointments();
      state.appointments = res.appointments || [];
    } catch (err) {
      state.error = err.message;
    } finally {
      state.loading = false;
      render();
    }
  }

  function openRescheduleModal(appt) {
    let chosenSlot = null;
    let chosenTz = appt.clientTimezone;

    const confirmBtn = el('button', {
      type: 'button',
      className: 'btn btn-primary',
      disabled: true,
      text: 'Confirm New Time',
      onClick: async () => {
        if (!chosenSlot) return;
        confirmBtn.disabled = true;
        confirmBtn.textContent = 'Rescheduling…';
        try {
          await rescheduleAppointment(appt.id, {
            slotStartUtc: chosenSlot.startUtc,
            clientTimezone: chosenTz,
          });
          closeModal();
          showToast('Session rescheduled and calendar updated.');
          await loadAppointments();
        } catch (err) {
          showToast(err.message, 'error');
          confirmBtn.disabled = false;
          confirmBtn.textContent = 'Confirm New Time';
        }
      },
    });

    const picker = createCalendarSlotPicker({
      serviceId: appt.serviceId,
      initialTimezone: appt.clientTimezone,
      excludeAppointmentId: appt.id,
      onTimezoneChange: (tz) => {
        chosenTz = tz;
        chosenSlot = null;
        confirmBtn.disabled = true;
      },
      onSelectSlot: (slot) => {
        chosenSlot = slot;
        confirmBtn.disabled = !slot;
      },
    });

    const body = el('div', {}, [
      el('p', {
        className: 'mb-md',
        text: `Select a new open slot for ${appt.serviceName} (${appt.durationMinutes} min). Synced Google Calendar events update automatically.`,
      }),
      picker.node,
    ]);

    openModal({
      title: `Reschedule ${appt.referenceCode}`,
      bodyNode: body,
      footerNodes: [
        el('button', { type: 'button', className: 'btn btn-secondary', text: 'Keep Current Time', onClick: closeModal }),
        confirmBtn,
      ],
    });
  }

  function openCancelModal(appt) {
    let reason = '';
    const confirmBtn = el('button', {
      type: 'button',
      className: 'btn btn-danger',
      text: 'Cancel Appointment',
      onClick: async () => {
        confirmBtn.disabled = true;
        confirmBtn.textContent = 'Cancelling…';
        try {
          await cancelAppointment(appt.id, { reason });
          closeModal();
          showToast('Appointment cancelled, slot released, and calendar updated.');
          await loadAppointments();
        } catch (err) {
          showToast(err.message, 'error');
          confirmBtn.disabled = false;
          confirmBtn.textContent = 'Cancel Appointment';
        }
      },
    });

    const body = el('div', {}, [
      el('p', {
        text: `Are you sure you want to cancel your ${appt.serviceName} (${appt.referenceCode})? The time slot will be released immediately and any synced Google Calendar invite will be removed.`,
      }),
      el('div', { className: 'form-field mt-md' }, [
        el('label', { className: 'form-label', for: 'cancel-reason-input', text: 'Optional note for Nilofer' }),
        el('textarea', {
          id: 'cancel-reason-input',
          className: 'textarea',
          maxlength: '300',
          placeholder: 'Optional reason or note…',
          onInput: (e) => { reason = e.target.value; },
        }),
      ]),
    ]);

    openModal({
      title: 'Cancel Therapy Session',
      bodyNode: body,
      footerNodes: [
        el('button', { type: 'button', className: 'btn btn-secondary', text: 'Keep Session', onClick: closeModal }),
        confirmBtn,
      ],
    });
  }

  function renderAuthGate() {
    const strengthFill = el('div', { className: 'strength-fill' });
    const strengthLabel = el('span', { className: 'form-hint' });
    const updateStrength = (pw) => {
      const info = evaluatePasswordStrength(pw);
      strengthFill.className = info.level ? `strength-fill strength-${info.level}` : 'strength-fill';
      strengthLabel.textContent = info.label;
    };
    updateStrength(state.form.password);

    const card = el('div', { className: 'surface-card' });
    card.appendChild(
      el('div', { className: 'segmented-control mb-md' }, [
        el('button', {
          type: 'button',
          className: state.authTab === 'login' ? 'segmented-btn active' : 'segmented-btn',
          text: 'Sign In',
          onClick: () => {
            state.authTab = 'login';
            state.error = '';
            render();
          },
        }),
        el('button', {
          type: 'button',
          className: state.authTab === 'register' ? 'segmented-btn active' : 'segmented-btn',
          text: 'Create Client Account',
          onClick: () => {
            state.authTab = 'register';
            state.error = '';
            render();
          },
        }),
      ])
    );

    if (state.error) {
      card.appendChild(el('div', { className: 'alert alert-error', role: 'alert', text: state.error }));
    }

    const form = el('form', {
      onSubmit: async (evt) => {
        evt.preventDefault();
        state.error = '';
        state.submitting = true;
        render();
        try {
          const res =
            state.authTab === 'login'
              ? await loginAccount({ email: state.form.email, password: state.form.password })
              : await registerClient({
                  fullName: state.form.fullName,
                  email: state.form.email,
                  password: state.form.password,
                });
          state.form.password = '';
          setAuthUser(res.user);
          showToast(`Welcome, ${res.user.fullName}.`);
          await loadAppointments();
        } catch (err) {
          state.error = err.message;
        } finally {
          state.submitting = false;
          render();
        }
      },
    });

    if (state.authTab === 'register') {
      form.appendChild(
        el('div', { className: 'form-field' }, [
          el('label', { className: 'form-label', for: 'portal-name', text: 'Full Name' }),
          el('input', {
            id: 'portal-name',
            type: 'text',
            className: 'input',
            required: true,
            autocomplete: 'name',
            value: state.form.fullName,
            onInput: (e) => { state.form.fullName = e.target.value; },
          }),
        ])
      );
    }

    form.appendChild(
      el('div', { className: 'form-field' }, [
        el('label', { className: 'form-label', for: 'portal-email', text: 'Email Address' }),
        el('input', {
          id: 'portal-email',
          type: 'email',
          className: 'input',
          required: true,
          autocomplete: 'email',
          value: state.form.email,
          onInput: (e) => { state.form.email = e.target.value; },
        }),
      ])
    );

    form.appendChild(
      el('div', { className: 'form-field' }, [
        el('label', {
          className: 'form-label',
          for: 'portal-pw',
          text: state.authTab === 'register' ? 'Passphrase (12+ characters)' : 'Passphrase',
        }),
        el('input', {
          id: 'portal-pw',
          type: 'password',
          className: 'input',
          required: true,
          autocomplete: state.authTab === 'register' ? 'new-password' : 'current-password',
          value: state.form.password,
          onInput: (e) => {
            state.form.password = e.target.value;
            if (state.authTab === 'register') updateStrength(e.target.value);
          },
        }),
        state.authTab === 'register' ? el('div', { className: 'strength-meter' }, [strengthFill]) : null,
        state.authTab === 'register' ? strengthLabel : null,
      ])
    );

    form.appendChild(
      el('div', { className: 'btn-row mt-md' }, [
        el('button', {
          type: 'submit',
          className: 'btn btn-primary',
          disabled: state.submitting,
          text: state.submitting
            ? 'Please wait…'
            : state.authTab === 'login'
              ? 'Sign In to My Sessions'
              : 'Create Account',
        }),
        el('button', {
          type: 'button',
          className: 'btn btn-ghost',
          text: 'Need to book first? Go to Schedule →',
          onClick: () => navigate('/schedule'),
        }),
      ])
    );

    card.appendChild(form);
    return card;
  }

  function renderAppointmentCard(appt, isUpcoming) {
    const formatted = formatSlotDateTime(appt.slotStartUtc, appt.clientTimezone);
    const safeSessionLink = safeHttpsUrl(appt.sessionLink);
    const safeGcalLink = safeHttpsUrl(appt.googleEventLink);
    const card = el('article', { className: 'surface-card appointment-card' });

    card.appendChild(
      el('div', { className: 'appointment-header' }, [
        el('div', {}, [
          el('div', { className: 'chip-list mb-sm' }, [
            el('span', { className: `badge badge-status-${appt.status}`, text: appt.status.replace('_', ' ') }),
            el('span', { className: 'badge', text: appt.referenceCode }),
            el('span', { className: 'badge badge-accent', text: formatPaymentStatus(appt.paymentStatus) }),
            appt.googleSyncStatus
              ? el('span', { className: 'badge', text: formatGoogleSyncStatus(appt.googleSyncStatus) })
              : null,
          ]),
          el('h3', { text: `${appt.serviceName} (${appt.durationMinutes} min)` }),
          el('p', { text: `${formatted.datePart} · ${formatted.timePart}` }),
        ]),
        el('span', { className: 'service-fee', text: appt.feeDisplay }),
      ])
    );

    card.appendChild(
      el('div', { className: 'appointment-meta' }, [
        el('span', { text: `Format: ${formatModality(appt.modality)}` }),
        el('span', { text: `Contact on file: ${appt.clientEmailMasked} · ${appt.clientPhoneMasked}` }),
        el('span', { text: `Timezone: ${appt.clientTimezone}` }),
      ])
    );

    if (safeSessionLink && isUpcoming && appt.status === 'confirmed') {
      card.appendChild(
        el('div', { className: 'gcal-status-banner mb-sm' }, [
          svgIcon('video', 16),
          el('span', {}, [
            'Session Link ready: ',
            el(
              'a',
              { href: safeSessionLink, target: '_blank', rel: 'noopener noreferrer' },
              ['Join Google Meet Session ', svgIcon('external', 13)]
            ),
          ]),
        ])
      );
    }

    if (appt.intakeNotes) {
      card.appendChild(
        el('div', { className: 'notes-box' }, [
          el('strong', { text: 'Your encrypted pre-session note: ' }),
          appt.intakeNotes,
        ])
      );
    }

    if (appt.status === 'cancelled' && appt.cancellationReason) {
      card.appendChild(
        el('p', { className: 'form-hint', text: `Cancellation note: ${appt.cancellationReason}` })
      );
    }

    if (isUpcoming && (appt.status === 'confirmed' || appt.status === 'pending')) {
      card.appendChild(
        el('div', { className: 'btn-row' }, [
          el(
            'a',
            {
              href: `/api/client/appointments/${encodeURIComponent(String(appt.id))}/ics`,
              className: 'btn btn-secondary btn-sm',
              download: `nymphaea-mind-${appt.referenceCode}.ics`,
            },
            [svgIcon('calendar', 14), ' Download .ics']
          ),
          el(
            'a',
            {
              href: safeGcalLink || buildGoogleCalendarUrl(appt, profile.practitioner_name),
              target: '_blank',
              rel: 'noopener noreferrer',
              className: 'btn btn-ghost btn-sm',
            },
            [safeGcalLink ? 'View Google Calendar Event ' : 'Add to Google Calendar ', svgIcon('external', 13)]
          ),
          el('button', {
            type: 'button',
            className: 'btn btn-secondary btn-sm',
            text: 'Reschedule',
            onClick: () => openRescheduleModal(appt),
          }),
          el('button', {
            type: 'button',
            className: 'btn btn-danger btn-sm',
            text: 'Cancel Session',
            onClick: () => openCancelModal(appt),
          }),
        ])
      );
    }

    return card;
  }

  function render() {
    container.replaceChildren();
    container.appendChild(
      el('div', { className: 'section-header' }, [
        el('span', { className: 'eyebrow', text: 'Private Client Portal' }),
        el('h1', { text: 'My Therapy Sessions' }),
        el('p', {
          className: 'lead',
          text: 'View upcoming appointments, access your Google Meet link, check payment status, or reschedule privately.',
        }),
      ])
    );

    if (!auth.user) {
      container.appendChild(renderAuthGate());
      return;
    }

    if (state.error) {
      container.appendChild(el('div', { className: 'alert alert-error', role: 'alert', text: state.error }));
    }

    container.appendChild(
      el('div', { className: 'btn-row btn-row-between mb-md' }, [
        el('p', { text: `Signed in as ${auth.user.fullName} (${auth.user.emailMasked})` }),
        el('button', {
          type: 'button',
          className: 'btn btn-primary',
          text: '+ Schedule New Session',
          onClick: () => navigate('/schedule'),
        }),
      ])
    );

    if (state.loading) {
      container.appendChild(el('div', { className: 'surface-card', text: 'Loading your sessions…' }));
      return;
    }

    const nowMs = Date.now();
    const upcoming = state.appointments.filter(
      (a) => (a.status === 'confirmed' || a.status === 'pending') && new Date(a.slotEndUtc).getTime() >= nowMs
    );
    const past = state.appointments.filter((a) => !upcoming.includes(a));

    container.appendChild(el('h2', { text: `Upcoming Sessions (${upcoming.length})` }));
    if (!upcoming.length) {
      container.appendChild(
        el('div', { className: 'surface-card-soft mb-md' }, [
          el('p', { text: 'You do not have any upcoming sessions scheduled yet.' }),
          el('button', {
            type: 'button',
            className: 'btn btn-primary btn-sm mt-sm',
            text: `Schedule with ${profile.display_name}`,
            onClick: () => navigate('/schedule'),
          }),
        ])
      );
    } else {
      container.appendChild(
        el(
          'div',
          { className: 'appointment-list mb-md' },
          upcoming.map((a) => renderAppointmentCard(a, true))
        )
      );
    }

    if (past.length) {
      container.appendChild(el('h2', { className: 'mt-lg', text: `Past & Cancelled (${past.length})` }));
      container.appendChild(
        el(
          'div',
          { className: 'appointment-list' },
          past.map((a) => renderAppointmentCard(a, false))
        )
      );
    }
  }

  render();
  if (auth.user) {
    loadAppointments();
  }

  return { node: root };
}
