import { submitAppointmentRequest, submitGpayPayment } from '../api.js';
import {
  closeModal,
  el,
  getBrowserTimezone,
  openModal,
  safeHttpsUrl,
  showToast,
  svgIcon,
} from '../ui.js';

const DEFAULT_GCAL_EMBED_URL =
  'https://calendar.google.com/calendar/appointments/schedules/AcZssZ3tjlaZXhT0uE7nGQclIKe05dqRd0TTRR2-k91OZpTgKhZb0YQxLJ_8EokrsO3aQWIdZGlfnM8b?gv=true';
const DEFAULT_GCAL_PUBLIC_URL = 'https://calendar.app.google/UC29q9EmHEpd1AXb6';

function copyToClipboard(text, successMsg) {
  if (!text) return;
  if (navigator.clipboard && navigator.clipboard.writeText) {
    navigator.clipboard
      .writeText(text)
      .then(() => showToast(successMsg))
      .catch(() => showToast('Copy unavailable in this browser.', 'error'));
  } else {
    showToast('Copy unavailable in this browser.', 'error');
  }
}

export function renderScheduleView(ctx) {
  const { practice, routeParams = {} } = ctx;
  const services = practice.services || [];
  const scheduling = practice.scheduling || {};
  const gcal = practice.googleCalendar || {};
  const profile = practice.profile;

  const initialService =
    services.find((s) => s.id === routeParams.preselectServiceId) || services[0] || null;

  const embedSrc = safeHttpsUrl(gcal.appointmentEmbedUrl) || DEFAULT_GCAL_EMBED_URL;
  const publicCalUrl = safeHttpsUrl(gcal.appointmentScheduleUrl) || DEFAULT_GCAL_PUBLIC_URL;

  const state = {
    service: initialService,
    timezone: getBrowserTimezone(scheduling.timezone || 'Asia/Kolkata'),
    paymentSubmission: null,
    form: {
      fullName: '',
      email: '',
      phone: '',
      gpayTransactionId: '',
      intakeNotes: '',
      confidentialityAccepted: false,
      paymentCompletedConfirmed: false,
    },
    submitting: false,
    error: '',
  };

  const root = el('section', { className: 'section-compact view-schedule' });
  const container = el('div', { className: 'container' });
  root.appendChild(container);

  function openQrModal() {
    const gpayUpiId = (profile.gpay_upi_id || '').trim();
    const feeLabel = state.service ? `${state.service.name} · ${state.service.fee_display}` : 'Session Payment';
    const body = el('div', { className: 'gpay-qr-modal-body' }, [
      el('p', { className: 'mb-sm', text: `Scan with Google Pay (GPay) to pay for ${feeLabel}.` }),
      el('img', {
        src: '/assets/gpay-qr.png',
        alt: 'Enlarged Google Pay (GPay) QR code',
        className: 'gpay-qr-modal-img',
      }),
      gpayUpiId
        ? el('p', { className: 'form-hint mt-sm', text: `UPI ID: ${gpayUpiId}` })
        : null,
    ]);
    const footer = [
      el('button', { type: 'button', className: 'btn btn-primary', text: 'Close', onClick: closeModal }),
    ];
    if (gpayUpiId) {
      footer.unshift(
        el('button', {
          type: 'button',
          className: 'btn btn-secondary',
          text: 'Copy GPay ID',
          onClick: () => copyToClipboard(gpayUpiId, 'Google Pay UPI ID copied!'),
        })
      );
    }
    openModal({
      title: 'Google Pay (GPay) QR Code',
      bodyNode: body,
      footerNodes: footer,
    });
  }

  function openPolicyModal() {
    const policy = profile.confidentiality_policy || {
      title: 'Confidentiality Document & Practice Policy',
      summary: 'Please review how confidentiality, scheduling, and cancellations work.',
      sections: [],
    };
    const body = el('div', {}, [
      el('p', { className: 'mb-md', text: policy.summary }),
      ...(policy.sections || []).map((sec) =>
        el('div', { className: 'policy-section' }, [
          el('h4', { text: sec.heading }),
          el('p', { text: sec.body }),
        ])
      ),
    ]);
    openModal({
      title: policy.title,
      bodyNode: body,
      footerNodes: [
        el('button', { type: 'button', className: 'btn btn-primary', text: 'Close', onClick: closeModal }),
      ],
    });
  }

  function openCustomTimeRequestModal() {
    const reqDraft = {
      serviceId: state.service?.id || null,
      fullName: state.form.fullName || '',
      email: state.form.email || '',
      phone: state.form.phone || '',
      clientTimezone: state.timezone,
      preferredWindows: '',
      reason: '',
    };

    const errBanner = el('div', { className: 'alert alert-error hidden', role: 'alert' });
    const submitBtn = el('button', {
      type: 'button',
      className: 'btn btn-primary',
      text: 'Send Time Request',
      onClick: async () => {
        errBanner.classList.add('hidden');
        submitBtn.disabled = true;
        submitBtn.textContent = 'Sending…';
        try {
          const res = await submitAppointmentRequest(reqDraft);
          closeModal();
          showToast(res.message || 'Custom time request sent to Nilofer.');
        } catch (err) {
          errBanner.textContent = err.message;
          errBanner.classList.remove('hidden');
          submitBtn.disabled = false;
          submitBtn.textContent = 'Send Time Request';
        }
      },
    });

    const body = el('div', {}, [
      el('p', {
        className: 'mb-md',
        text: `Can’t find a listed slot that fits your schedule? Share a few preferred days and time windows, and ${profile.display_name} will reach out directly.`,
      }),
      errBanner,
      el('div', { className: 'form-grid' }, [
        el('div', { className: 'form-field' }, [
          el('label', { className: 'form-label', for: 'req-name', text: 'Full Name *' }),
          el('input', {
            id: 'req-name',
            type: 'text',
            className: 'input',
            required: true,
            value: reqDraft.fullName,
            onInput: (e) => {
              reqDraft.fullName = e.target.value;
            },
          }),
        ]),
        el('div', { className: 'form-field' }, [
          el('label', { className: 'form-label', for: 'req-phone', text: 'Phone Number *' }),
          el('input', {
            id: 'req-phone',
            type: 'tel',
            className: 'input',
            required: true,
            placeholder: '+91 98765 43210',
            value: reqDraft.phone,
            onInput: (e) => {
              reqDraft.phone = e.target.value;
            },
          }),
        ]),
        el('div', { className: 'form-field form-field-full' }, [
          el('label', { className: 'form-label', for: 'req-email', text: 'Email Address *' }),
          el('input', {
            id: 'req-email',
            type: 'email',
            className: 'input',
            required: true,
            value: reqDraft.email,
            onInput: (e) => {
              reqDraft.email = e.target.value;
            },
          }),
        ]),
        el('div', { className: 'form-field form-field-full' }, [
          el('label', { className: 'form-label', for: 'req-windows', text: 'Preferred Days & Time Windows *' }),
          el('textarea', {
            id: 'req-windows',
            className: 'textarea',
            required: true,
            maxlength: '500',
            placeholder: 'e.g., Weekday evenings after 7:00 PM, or Saturday mornings',
            onInput: (e) => {
              reqDraft.preferredWindows = e.target.value;
            },
          }),
        ]),
        el('div', { className: 'form-field form-field-full' }, [
          el('label', { className: 'form-label', for: 'req-reason', text: 'Brief reason for seeking support (optional)' }),
          el('textarea', {
            id: 'req-reason',
            className: 'textarea',
            maxlength: '1000',
            placeholder: 'Optional context…',
            onInput: (e) => {
              reqDraft.reason = e.target.value;
            },
          }),
        ]),
      ]),
    ]);

    openModal({
      title: 'Request an Alternative Appointment Time',
      bodyNode: body,
      footerNodes: [
        el('button', { type: 'button', className: 'btn btn-secondary', text: 'Cancel', onClick: closeModal }),
        submitBtn,
      ],
    });
  }

  // Keep the Google Calendar iframe node mounted across service/form state updates so it never flickers
  const gcalIframe = el('iframe', {
    src: embedSrc,
    className: 'gcal-embed-frame',
    title: `Live Google Calendar Appointment Schedule for ${profile.practitioner_name}`,
    loading: 'eager',
    referrerpolicy: 'no-referrer-when-downgrade',
  });

  const serviceStripHost = el('div', { className: 'grid-3 mb-lg' });
  const paymentPanelHost = el('aside', {
    className: 'surface-card gpay-side-panel',
    'aria-label': 'Google Pay payment confirmation',
  });

  function renderServiceStrip() {
    serviceStripHost.replaceChildren();
    for (const svc of services) {
      const selected = state.service && state.service.id === svc.id;
      const durationLabel = svc.duration_minutes === 75 ? '1 hr 15 min' : `${svc.duration_minutes} min`;
      serviceStripHost.appendChild(
        el(
          'button',
          {
            type: 'button',
            className: selected
              ? 'surface-card service-card service-card-selectable selected'
              : 'surface-card service-card service-card-selectable',
            'aria-pressed': selected ? 'true' : 'false',
            onClick: () => {
              state.service = svc;
              renderServiceStrip();
              renderPaymentPanel();
            },
          },
          [
            el('div', {}, [
              el('div', { className: 'service-meta-row mb-sm' }, [
                el('span', { className: 'badge badge-accent', text: durationLabel }),
                el('span', { className: 'service-fee', text: svc.fee_display }),
              ]),
              el('h3', { text: svc.name }),
              el('p', { text: svc.description }),
            ]),
          ]
        )
      );
    }
  }

  function renderPaymentPanel() {
    paymentPanelHost.replaceChildren();
    const gpayUpiId = (profile.gpay_upi_id || '').trim();
    const durationLabel = state.service
      ? state.service.duration_minutes === 75
        ? '1 hr 15 min'
        : `${state.service.duration_minutes} min`
      : '';

    const gpayInfoCol = el('div', {}, [
      el('div', { className: 'summary-therapist-row mb-md' }, [
        el('img', {
          src: '/assets/nilofer-portrait.jpg',
          alt: `Portrait of ${profile.practitioner_name}`,
          className: 'summary-therapist-avatar',
          width: '48',
          height: '48',
        }),
        el('div', {}, [
          el('h2', { className: 'gpay-panel-title', text: 'Confirm via Google Pay (GPay)' }),
          el('p', { className: 'form-hint', text: `${profile.practitioner_name} · ${profile.credentials}` }),
        ]),
      ]),
      el('div', { className: 'gpay-card' }, [
        el('div', { className: 'gpay-card-header' }, [
          el('div', {}, [
            el('span', { className: 'badge badge-accent', text: 'Google Pay (GPay) Only' }),
            el('h3', {
              className: 'mt-sm',
              text: state.service ? `${state.service.name} (${durationLabel})` : 'Select a session above',
            }),
          ]),
          el('span', { className: 'gpay-amount', text: state.service?.fee_display || '—' }),
        ]),
        el('div', { className: 'gpay-qr-wrap mt-md' }, [
          el(
            'button',
            {
              type: 'button',
              className: 'gpay-qr-trigger',
              'aria-label': 'Enlarge Google Pay QR code',
              onClick: openQrModal,
            },
            [
              el('img', {
                src: '/assets/gpay-qr.png',
                alt: 'Google Pay (GPay) QR code to pay session fee',
                className: 'gpay-qr-img',
              }),
            ]
          ),
          el('p', {
            className: 'form-hint gpay-qr-caption',
            text: `Scan with Google Pay (GPay) to pay ${state.service?.fee_display || 'the session fee'}, then enter your Transaction / UTR ID.`,
          }),
          el('button', {
            type: 'button',
            className: 'btn btn-ghost btn-sm mt-sm',
            text: 'Enlarge QR Code',
            onClick: openQrModal,
          }),
        ]),
        gpayUpiId
          ? el('div', { className: 'gpay-handle-row' }, [
              el('div', {}, [
                el('span', { className: 'form-hint', text: 'Google Pay (GPay) UPI ID' }),
                el('div', { className: 'gpay-handle-value', text: gpayUpiId }),
              ]),
              el('button', {
                type: 'button',
                className: 'btn btn-secondary btn-sm',
                text: 'Copy GPay ID',
                onClick: () => copyToClipboard(gpayUpiId, 'Google Pay UPI ID copied!'),
              }),
            ])
          : null,
        el('p', {
          className: 'form-hint mt-sm',
          text: 'Your appointment is confirmed only once your Google Pay (GPay) payment has been received.',
        }),
      ]),
    ]);

    if (state.paymentSubmission) {
      const sub = state.paymentSubmission;
      paymentPanelHost.appendChild(
        el('div', { className: 'gpay-card' }, [
          el('div', { className: 'gcal-unlocked-header' }, [
            el('div', { className: 'confirm-icon-circle confirm-icon-sm' }, [svgIcon('check', 20)]),
            el('div', {}, [
              el('span', { className: 'badge badge-accent', text: 'GPay Reference Recorded' }),
              el('h3', { className: 'mt-sm', text: `${sub.serviceName} · ${sub.amountDisplay}` }),
            ]),
          ]),
          el('div', { className: 'gpay-receipt-strip mt-md' }, [
            el('span', { className: 'ref-code-pill ref-pill-inline', text: `Ref: ${sub.paymentCode}` }),
            el('span', { className: 'badge', text: `GPay ID: ${sub.gpayTransactionId}` }),
          ]),
          el('p', {
            className: 'form-hint mt-sm',
            text: 'Your Google Pay (GPay) reference has been recorded. If you haven’t picked your time slot yet, select one on the Google Calendar above. Your session is finalized once payment receipt is verified.',
          }),
          el('div', { className: 'btn-row mt-md' }, [
            el('button', {
              type: 'button',
              className: 'btn btn-secondary btn-sm',
              text: 'Copy GPay ID',
              onClick: () => copyToClipboard(sub.gpayTransactionId, 'GPay Transaction ID copied!'),
            }),
            el('button', {
              type: 'button',
              className: 'btn btn-ghost btn-sm',
              text: 'Submit another payment',
              onClick: () => {
                state.paymentSubmission = null;
                state.form.gpayTransactionId = '';
                renderPaymentPanel();
              },
            }),
          ]),
        ])
      );
      return;
    }

    const formCol = el('div', {});
    if (state.error) {
      formCol.appendChild(
        el('div', { className: 'alert alert-error', role: 'alert', text: state.error })
      );
    }

    const form = el('form', {
      onSubmit: async (evt) => {
        evt.preventDefault();
        state.error = '';
        if (!state.service) {
          state.error = 'Please select a session above.';
          renderPaymentPanel();
          return;
        }
        if (
          !state.form.fullName.trim() ||
          !state.form.email.trim() ||
          !state.form.phone.trim() ||
          !state.form.gpayTransactionId.trim()
        ) {
          state.error = 'Please fill in your name, phone, email, and Google Pay Transaction ID.';
          renderPaymentPanel();
          return;
        }
        if (!state.form.confidentialityAccepted || !state.form.paymentCompletedConfirmed) {
          state.error = 'Please accept the policy and confirm your Google Pay (GPay) payment.';
          renderPaymentPanel();
          return;
        }

        state.submitting = true;
        renderPaymentPanel();

        try {
          const res = await submitGpayPayment({
            serviceId: state.service.id,
            fullName: state.form.fullName.trim(),
            email: state.form.email.trim(),
            phone: state.form.phone.trim(),
            pronouns: '',
            gpayTransactionId: state.form.gpayTransactionId.trim(),
            intakeNotes: state.form.intakeNotes.trim(),
            confidentialityAccepted: state.form.confidentialityAccepted,
            consentAccepted: state.form.confidentialityAccepted,
            paymentCompletedConfirmed: state.form.paymentCompletedConfirmed,
          });
          state.paymentSubmission = res.paymentSubmission;
          showToast('GPay payment reference recorded for confirmation!');
        } catch (err) {
          state.error = err.message || 'Could not record your Google Pay payment reference.';
        } finally {
          state.submitting = false;
          renderPaymentPanel();
        }
      },
    });

    form.appendChild(
      el('div', { className: 'form-stack' }, [
        el('div', { className: 'form-field' }, [
          el('label', { className: 'form-label', for: 'gpay-name', text: 'Full Name *' }),
          el('input', {
            id: 'gpay-name',
            type: 'text',
            className: 'input',
            required: true,
            maxlength: '100',
            autocomplete: 'name',
            value: state.form.fullName,
            onInput: (e) => {
              state.form.fullName = e.target.value;
            },
          }),
        ]),
        el('div', { className: 'form-field' }, [
          el('label', { className: 'form-label', for: 'gpay-phone', text: 'Phone Number *' }),
          el('input', {
            id: 'gpay-phone',
            type: 'tel',
            className: 'input',
            required: true,
            placeholder: '+91 98765 43210',
            autocomplete: 'tel',
            value: state.form.phone,
            onInput: (e) => {
              state.form.phone = e.target.value;
            },
          }),
        ]),
        el('div', { className: 'form-field' }, [
          el('label', { className: 'form-label', for: 'gpay-email', text: 'Email Address *' }),
          el('input', {
            id: 'gpay-email',
            type: 'email',
            className: 'input',
            required: true,
            autocomplete: 'email',
            value: state.form.email,
            onInput: (e) => {
              state.form.email = e.target.value;
            },
          }),
        ]),
        el('div', { className: 'form-field' }, [
          el('label', {
            className: 'form-label',
            for: 'gpay-txn-id',
            text: 'Google Pay (GPay) Transaction ID / UTR *',
          }),
          el('input', {
            id: 'gpay-txn-id',
            type: 'text',
            className: 'input',
            required: true,
            minlength: '6',
            maxlength: '80',
            placeholder: 'e.g., 432198765432',
            value: state.form.gpayTransactionId,
            onInput: (e) => {
              state.form.gpayTransactionId = e.target.value;
            },
          }),
        ]),
        el('div', { className: 'form-field' }, [
          el('label', {
            className: 'form-label',
            for: 'gpay-notes',
            text: 'Brief note for Nilofer (optional)',
          }),
          el('textarea', {
            id: 'gpay-notes',
            className: 'textarea',
            rows: '2',
            maxlength: '1500',
            placeholder: 'Optional note…',
            value: state.form.intakeNotes,
            onInput: (e) => {
              state.form.intakeNotes = e.target.value;
            },
          }),
        ]),
        el('div', { className: 'form-field' }, [
          el('label', { className: 'checkbox-row' }, [
            el('input', {
              type: 'checkbox',
              required: true,
              checked: state.form.confidentialityAccepted,
              onChange: (e) => {
                state.form.confidentialityAccepted = e.target.checked;
              },
            }),
            el('span', {}, [
              'I accept the ',
              el('button', {
                type: 'button',
                className: 'inline-link-btn',
                text: 'Confidentiality Document & 24-hr cancellation policy',
                onClick: openPolicyModal,
              }),
              '.',
            ]),
          ]),
        ]),
        el('div', { className: 'form-field' }, [
          el('label', { className: 'checkbox-row' }, [
            el('input', {
              type: 'checkbox',
              required: true,
              checked: state.form.paymentCompletedConfirmed,
              onChange: (e) => {
                state.form.paymentCompletedConfirmed = e.target.checked;
              },
            }),
            el('span', {
              text: `I have completed the Google Pay (GPay) payment of ${state.service?.fee_display || 'the session fee'}.`,
            }),
          ]),
        ]),
        el('button', {
          type: 'submit',
          className: 'btn btn-primary btn-full',
          disabled: state.submitting,
          text: state.submitting ? 'Recording GPay Reference…' : 'Submit GPay Payment Reference',
        }),
      ])
    );

    formCol.appendChild(form);
    paymentPanelHost.appendChild(el('div', { className: 'gpay-full-grid' }, [gpayInfoCol, formCol]));
  }

  // Build static page skeleton once (iframe stays mounted!)
  container.appendChild(
    el('div', { className: 'section-header' }, [
      el('span', { className: 'eyebrow', text: 'Online Therapy Booking · Google Meet' }),
      el('h1', { text: `Schedule a session with ${profile.practitioner_name}` }),
      el('p', {
        className: 'lead',
        text:
          'Choose your session, pick a live open slot directly on Google Calendar, and submit your Google Pay (GPay) payment reference to confirm.',
      }),
    ])
  );

  container.appendChild(serviceStripHost);

  const calendarCard = el('div', { className: 'surface-card gcal-embed-card' }, [
    el('div', { className: 'service-meta-row mb-sm' }, [
      el('h2', { text: 'Live Google Calendar Availability' }),
      el('span', { className: 'badge badge-accent', text: 'Online · Google Meet' }),
    ]),
    el('div', { className: 'gcal-status-banner mb-md' }, [
      svgIcon('calendar', 16),
      el('span', {
        text: 'Slots below load live from Google Calendar. Appointments are finalized once your Google Pay (GPay) payment is received.',
      }),
    ]),
    el('div', { className: 'gcal-embed-shell' }, [gcalIframe]),
    el('div', { className: 'surface-card-soft mt-md btn-row btn-row-between' }, [
      el('div', {}, [
        el('strong', { text: 'Prefer another time or opening in a new tab?' }),
        el('p', {
          className: 'form-hint',
          text: `Open Google Calendar directly or share preferred times with ${profile.display_name}.`,
        }),
      ]),
      el('div', { className: 'btn-row' }, [
        el(
          'a',
          {
            href: publicCalUrl,
            target: '_blank',
            rel: 'noopener noreferrer',
            className: 'btn btn-secondary btn-sm',
          },
          ['Open Google Calendar ', svgIcon('external', 14)]
        ),
        el('button', {
          type: 'button',
          className: 'btn btn-secondary btn-sm',
          text: 'Request Another Time',
          onClick: openCustomTimeRequestModal,
        }),
      ]),
    ]),
  ]);

  const splitLayout = el('div', { className: 'schedule-embed-layout' }, [
    calendarCard,
    paymentPanelHost,
  ]);
  container.appendChild(splitLayout);

  renderServiceStrip();
  renderPaymentPanel();

  return { node: root };
}
