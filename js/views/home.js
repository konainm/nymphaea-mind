import { fetchNextAvailability } from '../api.js';
import { assetUrl } from '../static-data.js';
import { el, formatShortDate, getBrowserTimezone, safeHttpsUrl, svgIcon } from '../ui.js';

export function renderHomeView(ctx) {
  const { practice, navigate } = ctx;
  const profile = practice.profile;
  const services = practice.services || [];
  const gcal = practice.googleCalendar || {};
  const root = el('div', { className: 'view-home' });

  // ---- Hero Section ----
  const useLiveSyncedApi = Boolean(gcal.availabilitySynced);
  const nextSlotValue = el('span', {
    className: 'floating-slot-value',
    text: useLiveSyncedApi ? 'Checking live availability…' : 'View live open slots & book →',
  });

  const heroSection = el('section', { className: 'hero-section' }, [
    el('div', { className: 'container hero-grid' }, [
      el('div', { className: 'hero-text' }, [
        el('span', {
          className: 'eyebrow',
          text: `${profile.practitioner_name} · ${profile.credentials}`,
        }),
        el('h1', { className: 'hero-title' }, [
          'A calm, grounded space for ',
          el('em', { text: 'thoughtful therapy' }),
          ' with ',
          profile.display_name,
          '.',
        ]),
        el('p', {
          className: 'hero-copy',
          text: profile.intro_summary,
        }),
        el('div', { className: 'btn-row' }, [
          el('button', {
            type: 'button',
            className: 'btn btn-primary btn-lg',
            text: 'Book a Session',
            onClick: () => navigate('/schedule'),
          }),
          el('button', {
            type: 'button',
            className: 'btn btn-secondary btn-lg',
            text: `Meet ${profile.display_name}`,
            onClick: () => navigate('/about'),
          }),
        ]),
        el('div', { className: 'hero-trust-row' }, [
          el('span', { className: 'hero-trust-item' }, [svgIcon('lock', 15), 'Confidential & private']),
          el('span', { className: 'hero-trust-item' }, [
            svgIcon('video', 15),
            'Online via Google Meet',
          ]),
          el('span', { className: 'hero-trust-item' }, [
            svgIcon('calendar', 15),
            'Live Google Calendar booking',
          ]),
        ]),
      ]),

      el('div', { className: 'hero-visual' }, [
        el('div', { className: 'hero-image-frame' }, [
          el('img', {
            src: assetUrl('assets/hero-sanctuary.jpg'),
            alt: 'Calm morning pond with ivory water lilies reflecting gentle light',
            className: 'hero-image',
          }),
        ]),
        el(
          'button',
          {
            type: 'button',
            className: 'floating-slot-card floating-slot-card-btn',
            onClick: () => navigate('/schedule'),
          },
          [
            el('span', { className: 'floating-pulse', 'aria-hidden': 'true' }),
            el('div', {}, [
              el('span', {
                className: 'floating-slot-label',
                text: useLiveSyncedApi ? 'Next Open Session' : 'Live Google Calendar',
              }),
              nextSlotValue,
            ]),
          ]
        ),
      ]),
    ]),
  ]);
  root.appendChild(heroSection);

  // Only poll backend API next-slot when live API/iCal calendar sync is active (never show stale local dates)
  const firstService = services[0];
  let pollTimer = null;
  let onVisibility = null;
  let disposed = false;

  if (useLiveSyncedApi && firstService) {
    const tz = getBrowserTimezone(practice.scheduling?.timezone || 'Asia/Kolkata');

    const refreshNextSlot = async () => {
      if (disposed) return;
      try {
        const res = await fetchNextAvailability({ serviceId: firstService.id, tz });
        if (disposed) return;
        const slot = res.nextSlot;
        if (slot && slot.localDate && slot.localLabel) {
          nextSlotValue.textContent = `${formatShortDate(slot.localDate)} at ${slot.localLabel}`;
        } else {
          nextSlotValue.textContent = 'View live open slots & book →';
        }
      } catch {
        if (!disposed && nextSlotValue.textContent === 'Checking live availability…') {
          nextSlotValue.textContent = 'View live open slots & book →';
        }
      }
    };

    refreshNextSlot();
    const pollMs = Math.max(30, Math.min(120, Number(gcal.pollIntervalSeconds) || 60)) * 1000;
    pollTimer = window.setInterval(() => {
      if (!document.hidden) refreshNextSlot();
    }, pollMs);
    onVisibility = () => {
      if (!document.hidden) refreshNextSlot();
    };
    document.addEventListener('visibilitychange', onVisibility);
  }

  // ---- Therapy Modalities (4 Evidence-Based Approaches from Doc) ----
  const approaches = profile.approaches || [];
  root.appendChild(
    el('section', { className: 'section' }, [
      el('div', { className: 'container' }, [
        el('div', { className: 'section-header' }, [
          el('span', { className: 'eyebrow', text: 'Therapy Modalities' }),
          el('h2', { text: 'Integrative, evidence-based care tailored to your pace.' }),
          el('p', {
            className: 'lead',
            text:
              'Named after Nymphaea—the water lily that roots steadily beneath the surface and opens calmly toward light—Nymphaea Mind blends clinical depth with warmth and human attunement.',
          }),
        ]),
        el(
          'div',
          { className: 'grid-2' },
          approaches.map((item, idx) =>
            el('article', { className: 'surface-card pillar-card' }, [
              el('span', { className: 'pillar-num', text: `0${idx + 1}` }),
              el('h3', { text: item.title }),
              el('p', { text: item.description }),
            ])
          )
        ),
      ]),
    ])
  );

  // ---- Areas I Work With (All 7 Areas from Doc) ----
  const areas = profile.specialties || [];
  root.appendChild(
    el('section', { className: 'section-compact' }, [
      el('div', { className: 'container' }, [
        el('div', { className: 'surface-card-soft' }, [
          el('div', { className: 'section-header mb-md' }, [
            el('span', { className: 'eyebrow', text: 'Areas I Work With' }),
            el('h2', { text: 'Support across emotional, relational, and life challenges' }),
            el('p', {
              className: 'lead',
              text:
                'You do not need a neat label or a prepared script to begin therapy. Here are the primary areas Nilofer supports clients through:',
            }),
          ]),
          el(
            'div',
            { className: 'areas-grid' },
            areas.map((area) =>
              el('div', { className: 'area-pill-card' }, [
                el('span', { className: 'area-dot', 'aria-hidden': 'true' }),
                el('span', { text: area }),
              ])
            )
          ),
        ]),
      ]),
    ])
  );

  // ---- Meet Nilofer Zafar Editorial Teaser ----
  const safeLinkedIn = safeHttpsUrl(profile.linkedin_url);
  root.appendChild(
    el('section', { className: 'section-compact' }, [
      el('div', { className: 'container' }, [
        el('div', { className: 'surface-card nilofer-feature-grid' }, [
          el('div', { className: 'practice-photo-frame' }, [
            el('img', {
              src: assetUrl('assets/nilofer-portrait.jpg'),
              alt: `Portrait of ${profile.practitioner_name}, Psychotherapist`,
              className: 'practice-photo',
            }),
            el('div', { className: 'monogram-badge' }, [
              el('div', { className: 'monogram-circle', 'aria-hidden': 'true', text: 'NZ' }),
              el('div', {}, [
                el('div', { className: 'monogram-name', text: profile.practitioner_name }),
                el('div', { className: 'monogram-role', text: profile.credentials }),
              ]),
            ]),
          ]),

          el('div', {}, [
            el('span', { className: 'eyebrow', text: 'Your Therapist' }),
            el('h2', { text: `Meet ${profile.practitioner_name}` }),
            el('p', { className: 'form-hint mb-sm', text: `${profile.credentials} · ${profile.location}` }),
            el('p', { className: 'lead', text: (profile.bio_paragraphs || [])[0] || profile.intro_summary }),
            el('blockquote', { className: 'quote-block', text: `“${profile.philosophy_quote}”` }),
            el('div', { className: 'btn-row' }, [
              el('button', {
                type: 'button',
                className: 'btn btn-primary',
                text: `More About ${profile.display_name}`,
                onClick: () => navigate('/about'),
              }),
              safeLinkedIn
                ? el(
                    'a',
                    {
                      href: safeLinkedIn,
                      target: '_blank',
                      rel: 'noopener noreferrer',
                      className: 'btn btn-secondary',
                    },
                    ['View LinkedIn Profile ', svgIcon('external', 15)]
                  )
                : null,
            ]),
          ]),
        ]),
      ]),
    ])
  );

  // ---- Services / Therapy Sessions + Payment & Terms ----
  root.appendChild(
    el('section', { className: 'section' }, [
      el('div', { className: 'container' }, [
        el('div', { className: 'section-header' }, [
          el('span', { className: 'eyebrow', text: 'Services & Transparent Fees' }),
          el('h2', { text: 'Therapy sessions & clinical supervision' }),
          el('p', {
            className: 'lead',
            text: profile.session_fee_note,
          }),
        ]),
        el(
          'div',
          { className: 'grid-3' },
          services.map((svc) => {
            const durationLabel =
              svc.duration_minutes === 75
                ? '1 hr 15 min'
                : `${svc.duration_minutes} min`;

            return el('article', { className: 'surface-card service-card' }, [
              el('div', {}, [
                el('div', { className: 'service-meta-row mb-sm' }, [
                  el('span', { className: 'badge badge-accent', text: durationLabel }),
                  el('span', { className: 'service-fee', text: svc.fee_display }),
                ]),
                el('h3', { text: svc.name }),
                el('p', { text: svc.description }),
              ]),
              el('div', { className: 'service-meta-row mt-md' }, [
                el('div', { className: 'chip-list' }, [
                  el('span', { className: 'badge', text: 'Online · Google Meet' }),
                ]),
                el('button', {
                  type: 'button',
                  className: 'btn btn-primary btn-sm',
                  text: 'Book →',
                  onClick: () => navigate('/schedule', { preselectServiceId: svc.id }),
                }),
              ]),
            ]);
          })
        ),

        // Payment Method & Terms Summary strip
        el('div', { className: 'surface-card-soft mt-lg' }, [
          el('div', { className: 'grid-2' }, [
            el('div', {}, [
              el('span', { className: 'eyebrow', text: 'Payment Method' }),
              el('h3', { text: 'Simple Google Pay (GPay) payment' }),
              el(
                'ul',
                { className: 'plain-list mt-sm' },
                (profile.payment_methods || []).map((pm) =>
                  el('li', {}, [el('strong', { text: `${pm.label}: ` }), pm.detail])
                )
              ),
            ]),
            el('div', {}, [
              el('span', { className: 'eyebrow', text: 'Booking & Cancellation Terms' }),
              el('h3', { text: 'Confirmation & rescheduling clarity' }),
              el('p', { text: profile.payment_confirmation_policy }),
              el('p', {
                className: 'form-hint mt-sm',
                text: `Free rescheduling or cancellation with at least ${practice.scheduling?.cancellationNoticeHours ?? 24} hours' advance notice.`,
              }),
            ]),
          ]),
        ]),
      ]),
    ])
  );

  // ---- How 4-Step GPay + Live Google Calendar Booking Works ----
  const flowSteps = [
    { n: '01', title: 'Select Session', desc: 'Choose Individual (50 min), Couples (1 hr 15 min), or 1-on-1 Supervision with transparent INR & USD fees.' },
    { n: '02', title: 'Confidentiality & Policy', desc: 'Review the confidentiality document, ethical limits, and 24-hour rescheduling policy before proceeding.' },
    { n: '03', title: 'Pay via Google Pay (GPay)', desc: 'Complete your GPay transfer and submit your GPay Transaction ID so your payment can be verified.' },
    { n: '04', title: 'Book Live on Google Calendar', desc: 'Pick an open slot directly on Nilofer’s live Google Calendar and receive your Google Meet invite automatically.' },
  ];

  root.appendChild(
    el('section', { className: 'section-compact' }, [
      el('div', { className: 'container' }, [
        el('div', { className: 'surface-card-tint' }, [
          el('div', { className: 'section-header' }, [
            el('span', { className: 'eyebrow', text: 'Clear 4-Step Booking Flow' }),
            el('h2', { text: 'From choosing a session to live Google Calendar confirmation' }),
          ]),
          el(
            'div',
            { className: 'grid-2' },
            flowSteps.map((st) =>
              el('div', {}, [
                el('span', { className: 'pillar-num', text: st.n }),
                el('h3', { text: st.title }),
                el('p', { text: st.desc }),
              ])
            )
          ),
          el('div', { className: 'btn-row mt-md' }, [
            el('button', {
              type: 'button',
              className: 'btn btn-primary',
              text: 'Open Live Booking Calendar',
              onClick: () => navigate('/schedule'),
            }),
          ]),
        ]),
      ]),
    ])
  );

  // ---- Client Reviews ----
  const reviews = profile.client_reviews || [];
  if (reviews.length) {
    root.appendChild(
      el('section', { className: 'section' }, [
        el('div', { className: 'container' }, [
          el('div', { className: 'section-header' }, [
            el('span', { className: 'eyebrow', text: 'Client Reflections' }),
            el('h2', { text: 'Words from clients & supervisees' }),
            el('p', {
              className: 'lead',
              text: 'Shared anonymously with permission to protect client confidentiality.',
            }),
          ]),
          el(
            'div',
            { className: 'grid-3' },
            reviews.map((rev) =>
              el('article', { className: 'surface-card review-card' }, [
                el('p', { className: 'review-quote', text: `“${rev.quote}”` }),
                el('div', { className: 'review-meta' }, [
                  el('strong', { text: rev.author }),
                  el('span', { className: 'form-hint', text: rev.context }),
                ]),
              ])
            )
          ),
        ]),
      ])
    );
  }

  // ---- Frequently Asked Questions (All 13 Questions from Doc) ----
  const faqs = profile.faqs || [];
  if (faqs.length) {
    root.appendChild(
      el('section', { className: 'section-compact', id: 'faq' }, [
        el('div', { className: 'container' }, [
          el('div', { className: 'section-header' }, [
            el('span', { className: 'eyebrow', text: 'Frequently Asked Questions' }),
            el('h2', { text: 'Everything to know before your first session' }),
            el('p', {
              className: 'lead',
              text: 'Answers on first sessions, fees, confidentiality, rescheduling, and crisis support.',
            }),
          ]),
          el(
            'div',
            { className: 'faq-list' },
            faqs.map((item) =>
              el('details', { className: 'faq-item' }, [
                el('summary', { text: item.q }),
                el('p', { className: 'faq-answer', text: item.a }),
              ])
            )
          ),
        ]),
      ])
    );
  }

  // ---- Mindfulness Extras Callout (Secondary) ----
  root.appendChild(
    el('section', { className: 'section-compact' }, [
      el('div', { className: 'container' }, [
        el('div', { className: 'surface-card btn-row btn-row-between' }, [
          el('div', {}, [
            el('span', { className: 'eyebrow', text: 'Optional Between-Session Extras' }),
            el('h3', { text: 'Need a quiet pause today?' }),
            el('p', {
              text:
                'Explore our guided breathing studio, 5-4-3-2-1 sensory grounding exercise, and private local reflection check-in.',
            }),
          ]),
          el('button', {
            type: 'button',
            className: 'btn btn-secondary',
            text: 'Explore Mindfulness Extras',
            onClick: () => navigate('/mindfulness'),
          }),
        ]),
      ]),
    ])
  );

  return {
    node: root,
    cleanup: () => {
      disposed = true;
      if (pollTimer !== null) {
        window.clearInterval(pollTimer);
        pollTimer = null;
      }
      if (onVisibility) {
        document.removeEventListener('visibilitychange', onVisibility);
        onVisibility = null;
      }
    },
  };
}
