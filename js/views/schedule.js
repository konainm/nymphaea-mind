import { submitAppointmentRequest, submitGpayPayment } from '../api.js';
import { assetUrl } from '../static-data.js';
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

/**
 * Extracts a numeric INR amount from a fee display string such as
 * "₹2,000 / $145 · 50 min" -> "2000" for constructing a safe UPI deep link.
 */
function extractInrAmount(feeDisplay) {
  const match = String(feeDisplay || '').match(/₹\s*([\d,]+)/);
  if (!match) return '';
  return match[1].replace(/,/g, '');
}

/**
 * Builds a strictly validated upi://pay deep link for mobile GPay / UPI apps.
 */
function buildUpiPayUrl({ upiId, payeeName, amountInr, note }) {
  const cleanId = String(upiId || '').trim();
  if (!/^[a-zA-Z0-9._-]{2,}@[a-zA-Z0-9.-]{2,}$/.test(cleanId)) {
    return '';
  }
  const params = new URLSearchParams({
    pa: cleanId,
    pn: String(payeeName || 'Nymphaea Mind').slice(0, 60),
    cu: 'INR',
  });
  if (amountInr && /^\d+$/.test(amountInr)) {
    params.set('am', amountInr);
  }
  if (note) {
    params.set('tn', String(note).slice(0, 60));
  }
  return `upi://pay?${params.toString()}`;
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
    activeStep: 1,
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
        src: assetUrl('assets/gpay-qr.png'),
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
            autocomplete: 'name',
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
            inputmode: 'tel',
            className: 'input',
            required: true,
            autocomplete: 'tel',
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
            inputmode: 'email',
            className: 'input',
            required: true,
            autocomplete: 'email',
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

  const stepNavHost = el('nav', {
    className: 'booking-step-nav',
    'aria-label': 'Booking steps',
  });
  const serviceSectionHost = el('div', { id: 'booking-step-session', className: 'booking-step-anchor' });
  const serviceStripHost = el('div', { className: 'grid-3 booking-service-grid mb-lg' });
  serviceSectionHost.appendChild(serviceStripHost);

  const paymentPanelHost = el('aside', {
    id: 'booking-step-payment',
    className: 'surface-card gpay-side-panel booking-step-anchor',
    'aria-label': 'Google Pay payment confirmation',
  });
  const mobileBarHost = el('div', {
    className: 'mobile-booking-bar',
    role: 'region',
    'aria-label': 'Selected session summary',
  });

  function scrollToStep(stepNum) {
    state.activeStep = stepNum;
    renderStepNav();
    renderMobileBar();
    const ids = {
      1: 'booking-step-session',
      2: 'booking-step-calendar',
      3: 'booking-step-payment',
    };
    const target = root.querySelector(`#${ids[stepNum]}`);
    if (target) {
      target.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }
  }

  function renderStepNav() {
    stepNavHost.replaceChildren();
    const steps = [
      { num: 1, label: 'Session' },
      { num: 2, label: 'Pick Slot' },
      { num: 3, label: 'Pay & Confirm' },
    ];
    for (const st of steps) {
      const isActive = state.activeStep === st.num;
      const isDone =
        (st.num === 1 && Boolean(state.service) && state.activeStep > 1) ||
        (st.num === 3 && Boolean(state.paymentSubmission));
      const cls = [
        'booking-step-pill',
        isActive ? 'active' : '',
        isDone ? 'done' : '',
      ]
        .filter(Boolean)
        .join(' ');
      stepNavHost.appendChild(
        el(
          'button',
          {
            type: 'button',
            className: cls,
            'aria-current': isActive ? 'step' : null,
            onClick: () => scrollToStep(st.num),
          },
          [
            el('span', { className: 'booking-step-num', text: isDone ? '✓' : String(st.num) }),
            el('span', { className: 'booking-step-label', text: st.label }),
          ]
        )
      );
    }
  }

  function renderMobileBar() {
    mobileBarHost.replaceChildren();
    const svcName = state.service ? state.service.name : 'Choose a session';
    const svcFee = state.service ? state.service.fee_display : 'INR & USD rates';

    let ctaText = 'Pick Time Slot →';
    let ctaAction = () => scrollToStep(2);

    if (state.paymentSubmission) {
      ctaText = 'View Calendar ↑';
      ctaAction = () => scrollToStep(2);
    } else if (state.activeStep === 2) {
      ctaText = 'Pay & Confirm →';
      ctaAction = () => scrollToStep(3);
    } else if (state.activeStep === 3) {
      ctaText = 'Back to Calendar ↑';
      ctaAction = () => scrollToStep(2);
    }

    mobileBarHost.appendChild(
      el('div', { className: 'mobile-booking-bar-inner' }, [
        el('div', { className: 'mobile-booking-bar-meta' }, [
          el('span', { className: 'mobile-booking-bar-title', text: svcName }),
          el('span', { className: 'mobile-booking-bar-fee', text: svcFee }),
        ]),
        el('button', {
          type: 'button',
          className: 'btn btn-primary btn-sm mobile-booking-bar-cta',
          text: ctaText,
          onClick: ctaAction,
        }),
      ])
    );
  }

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
              renderMobileBar();
            },
          },
          [
            el('div', {}, [
              el('div', { className: 'service-meta-row mb-sm' }, [
                el('span', {
                  className: selected ? 'badge badge-selected' : 'badge badge-accent',
                  text: selected ? `✓ Selected · ${durationLabel}` : durationLabel,
                }),
                el('span', { className: 'service-fee', text: svc.fee_display }),
              ]),
              el('h3', { text: svc.name }),
              el('p', { className: 'booking-service-desc', text: svc.description }),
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
    const upiPayUrl = buildUpiPayUrl({
      upiId: gpayUpiId,
      payeeName: profile.gpay_payee_name || profile.practice_name,
      amountInr: extractInrAmount(state.service?.fee_display),
      note: state.service ? `${state.service.name} - Nymphaea Mind` : 'Nymphaea Mind Session',
    });

    const gpayInfoCol = el('div', {}, [
      el('div', { className: 'summary-therapist-row mb-md' }, [
        el('img', {
          src: assetUrl('assets/nilofer-portrait.jpg'),
          alt: `Portrait of ${profile.practitioner_name}`,
          className: 'summary-therapist-avatar',
          width: '48',
          height: '48',
        }),
        el('div', {}, [
          el('span', { className: 'eyebrow', text: 'Step 3 · Payment Confirmation' }),
          el('h2', { className: 'gpay-panel-title', text: 'Confirm via Google Pay (GPay)' }),
          el('p', { className: 'form-hint', text: `${profile.practitioner_name} · ${profile.credentials}` }),
        ]),
      ]),
      el('div', { className: 'gpay-card' }, [
        el('div', { className: 'gpay-card-header' }, [
          el('div', {}, [
            el('span', { className: 'badge badge-accent', text: 'INR (GPay) & USD Placeholder' }),
            el('h3', {
              className: 'mt-sm',
              text: state.service ? `${state.service.name} (${durationLabel})` : 'Select a session above',
            }),
          ]),
          el('span', { className: 'gpay-amount', text: state.service?.fee_display || '—' }),
        ]),
        upiPayUrl
          ? el('div', { className: 'gpay-mobile-quick-actions mt-md' }, [
              el(
                'a',
                {
                  href: upiPayUrl,
                  className: 'btn btn-primary btn-full gpay-upi-deeplink',
                },
                ['Open Google Pay / UPI App ', svgIcon('external', 15)]
              ),
              el('p', {
                className: 'form-hint mt-xs',
                text: 'On mobile? Tap above to pay directly in GPay / UPI, or scan the QR below.',
              }),
            ])
          : null,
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
                src: assetUrl('assets/gpay-qr.png'),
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
            text: sub.staticMode
              ? 'Please save this reference code and GPay Transaction ID. Make sure you also select your preferred slot in the Google Calendar above so your Google Meet invite is sent.'
              : 'Your Google Pay (GPay) reference has been recorded. If you haven’t picked your time slot yet, select one on the Google Calendar above. Your session is finalized once payment receipt is verified.',
          }),
          el('div', { className: 'btn-row mt-md' }, [
            el('button', {
              type: 'button',
              className: 'btn btn-secondary btn-sm',
              text: 'Copy Reference',
              onClick: () =>
                copyToClipboard(
                  `${sub.paymentCode} (GPay ID: ${sub.gpayTransactionId})`,
                  'Booking reference copied!'
                ),
            }),
            el('button', {
              type: 'button',
              className: 'btn btn-ghost btn-sm',
              text: 'Submit another payment',
              onClick: () => {
                state.paymentSubmission = null;
                state.form.gpayTransactionId = '';
                renderStepNav();
                renderMobileBar();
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
          renderStepNav();
          renderMobileBar();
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
            inputmode: 'tel',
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
            inputmode: 'email',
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
            autocomplete: 'off',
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

  container.appendChild(stepNavHost);
  container.appendChild(serviceSectionHost);

  const calendarCard = el('div', { id: 'booking-step-calendar', className: 'surface-card gcal-embed-card booking-step-anchor' }, [
    el('div', { className: 'service-meta-row mb-sm' }, [
      el('div', {}, [
        el('span', { className: 'eyebrow', text: 'Step 2 · Live Availability' }),
        el('h2', { text: 'Live Google Calendar Availability' }),
      ]),
      el('div', { className: 'gcal-header-actions' }, [
        el('span', { className: 'badge badge-accent', text: 'Online · Google Meet' }),
        el(
          'a',
          {
            href: publicCalUrl,
            target: '_blank',
            rel: 'noopener noreferrer',
            className: 'btn btn-secondary btn-sm gcal-fullscreen-btn',
          },
          ['Full-Screen Calendar ', svgIcon('external', 14)]
        ),
      ]),
    ]),
    el('div', { className: 'gcal-status-banner mb-md' }, [
      svgIcon('calendar', 16),
      el('span', {
        text: 'Slots below load live from Google Calendar. Appointments are finalized once your Google Pay (GPay) payment is received.',
      }),
    ]),
    el('div', { className: 'gcal-embed-shell' }, [gcalIframe]),
    el('div', { className: 'surface-card-soft mt-md btn-row btn-row-between gcal-footer-bar' }, [
      el('div', {}, [
        el('strong', { text: 'Picked your time slot, or prefer opening in a new tab?' }),
        el('p', {
          className: 'form-hint',
          text: `Continue to GPay confirmation below, open Google Calendar full-screen, or request another time with ${profile.display_name}.`,
        }),
      ]),
      el('div', { className: 'btn-row' }, [
        el('button', {
          type: 'button',
          className: 'btn btn-primary btn-sm',
          text: 'Next: Pay & Confirm ↓',
          onClick: () => scrollToStep(3),
        }),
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
  root.appendChild(mobileBarHost);

  renderStepNav();
  renderServiceStrip();
  renderPaymentPanel();
  renderMobileBar();

  // Track active booking section smoothly while scrolling
  let observer = null;
  if (typeof window.IntersectionObserver === 'function') {
    observer = new window.IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          if (!entry.isIntersecting) continue;
          const id = entry.target.id;
          const nextStep =
            id === 'booking-step-session' ? 1 : id === 'booking-step-calendar' ? 2 : 3;
          if (state.activeStep !== nextStep) {
            state.activeStep = nextStep;
            renderStepNav();
            renderMobileBar();
          }
        }
      },
      { rootMargin: '-25% 0px -55% 0px', threshold: 0 }
    );
    observer.observe(serviceSectionHost);
    observer.observe(calendarCard);
    observer.observe(paymentPanelHost);
  }

  return {
    node: root,
    cleanup: () => {
      if (observer) observer.disconnect();
    },
  };
}
