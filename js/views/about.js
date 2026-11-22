import { el, svgIcon } from '../ui.js';

export function renderAboutView(ctx) {
  const { practice, navigate } = ctx;
  const profile = practice.profile;
  const scheduling = practice.scheduling || {};

  const root = el('div', { className: 'view-about' });

  // ---- Intro Split Hero ----
  root.appendChild(
    el('section', { className: 'section-compact' }, [
      el('div', { className: 'container' }, [
        el('div', { className: 'nilofer-feature-grid' }, [
          el('div', { className: 'practice-photo-frame' }, [
            el('img', {
              src: '/assets/practice-space.jpg',
              alt: 'Nymphaea Mind private consultation studio corner',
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
            el('span', { className: 'eyebrow', text: `Meet ${profile.display_name}` }),
            el('h1', { text: `${profile.practitioner_name}` }),
            el('p', { className: 'lead', text: profile.headline }),
            el('div', { className: 'chip-list mb-md' }, [
              el('span', { className: 'badge badge-accent', text: profile.location }),
              ...(profile.languages || ['English']).map((lang) =>
                el('span', { className: 'badge', text: `Languages: ${lang}` })
              ),
              el('span', {
                className: 'badge badge-clay',
                text: `Practice TZ: ${scheduling.timezone || 'America/New_York'}`,
              }),
            ]),
            el('blockquote', { className: 'quote-block', text: `“${profile.philosophy_quote}”` }),
            el('div', { className: 'btn-row mt-md' }, [
              el('button', {
                type: 'button',
                className: 'btn btn-primary btn-lg',
                text: `Schedule with ${profile.display_name}`,
                onClick: () => navigate('/schedule'),
              }),
              el(
                'a',
                {
                  href: profile.linkedin_url,
                  target: '_blank',
                  rel: 'noopener noreferrer',
                  className: 'btn btn-secondary btn-lg',
                },
                ['View Full LinkedIn Profile ', svgIcon('external', 16)]
              ),
            ]),
          ]),
        ]),
      ]),
    ])
  );

  // ---- Personal Welcome & Story ----
  root.appendChild(
    el('section', { className: 'section-compact' }, [
      el('div', { className: 'container' }, [
        el('div', { className: 'surface-card' }, [
          el('span', { className: 'eyebrow', text: 'A Personal Welcome' }),
          el('h2', { text: `Why I founded ${profile.practice_name}` }),
          ...(profile.bio_paragraphs || []).map((para) =>
            el('p', { className: 'lead', text: para })
          ),
        ]),
      ]),
    ])
  );

  // ---- Therapeutic Approach ----
  root.appendChild(
    el('section', { className: 'section-compact' }, [
      el('div', { className: 'container' }, [
        el('div', { className: 'section-header' }, [
          el('span', { className: 'eyebrow', text: 'Therapeutic Style' }),
          el('h2', { text: 'How we work together' }),
        ]),
        el(
          'div',
          { className: 'grid-3' },
          (profile.approaches || []).map((item, idx) =>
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

  // ---- Areas of Focus + Background & Fees ----
  root.appendChild(
    el('section', { className: 'section-compact' }, [
      el('div', { className: 'container grid-2' }, [
        el('div', { className: 'surface-card-soft' }, [
          el('span', { className: 'eyebrow', text: 'Areas of Focus' }),
          el('h2', { text: 'What clients often bring to sessions' }),
          el('p', {
            text:
              'You never need a neat label to start therapy. These are some of the themes Nilofer regularly supports clients through:',
          }),
          el(
            'div',
            { className: 'chip-list mt-md' },
            (profile.specialties || []).map((spec) => el('span', { className: 'chip', text: spec }))
          ),
        ]),

        el('div', { className: 'surface-card-soft' }, [
          el('span', { className: 'eyebrow', text: 'Fees & Practicalities' }),
          el('h2', { text: 'Transparent care & flexible options' }),
          el('p', { text: profile.session_fee_note }),
          el('div', { className: 'divider' }),
          el('p', {
            className: 'form-hint',
            text: `Standard scheduling policies: at least ${scheduling.minNoticeHours ?? 4} hours advance booking, ${scheduling.cancellationNoticeHours ?? 24}-hour notice for online rescheduling, and ${scheduling.bufferMinutes ?? 15}-minute restorative breaks between sessions.`,
          }),
          el('div', { className: 'btn-row mt-md' }, [
            el('button', {
              type: 'button',
              className: 'btn btn-primary',
              text: 'Book a Complimentary Intro Call',
              onClick: () => navigate('/schedule'),
            }),
          ]),
        ]),
      ]),
    ])
  );

  // ---- Background & LinkedIn Timeline ----
  root.appendChild(
    el('section', { className: 'section-compact' }, [
      el('div', { className: 'container' }, [
        el('div', { className: 'section-header' }, [
          el('span', { className: 'eyebrow', text: 'Background & Experience' }),
          el('h2', { text: 'Professional journey & credentials' }),
          el('p', {
            text:
              'Explore Nilofer’s current highlights below or open her full professional profile directly on LinkedIn.',
          }),
        ]),
        el(
          'div',
          { className: 'timeline mb-md' },
          (profile.credentials_timeline || []).map((entry) =>
            el('div', { className: 'timeline-item' }, [
              el('div', { className: 'timeline-period', text: entry.period }),
              el('div', {}, [
                el('h3', { text: entry.title }),
                el('p', { text: entry.detail }),
              ]),
            ])
          )
        ),
        el('div', { className: 'btn-row' }, [
          el(
            'a',
            {
              href: profile.linkedin_url,
              target: '_blank',
              rel: 'noopener noreferrer',
              className: 'btn btn-secondary',
            },
            ['Open Nilofer’s LinkedIn Profile ', svgIcon('external', 15)]
          ),
          el('button', {
            type: 'button',
            className: 'btn btn-ghost btn-sm',
            text: 'Are you Nilofer? Edit this bio in Practitioner Portal →',
            onClick: () => navigate('/practitioner'),
          }),
        ]),
      ]),
    ])
  );

  // ---- FAQ Accordion ----
  const faqs = [
    {
      q: 'What happens during the complimentary 15-minute intro consultation?',
      a: 'It is a gentle, low-pressure conversation where you can share briefly what brings you to therapy, hear how Nilofer works, ask any questions about sessions or fees, and decide whether working together feels comfortable.',
    },
    {
      q: 'Do you offer both telehealth and in-person therapy?',
      a: 'Yes. Introductory consultations are held via convenient telehealth, while intake, 50-minute individual sessions, and 80-minute extended sessions offer both private telehealth and in-person options (configurable inside the scheduling flow).',
    },
    {
      q: 'How is my privacy protected when I schedule online?',
      a: 'Your contact phone number and optional pre-session intake notes are encrypted at rest with AES-256-GCM before being saved, sessions use hardened HttpOnly cookies with CSRF protection, and only you and Nilofer can access your booking details.',
    },
    {
      q: 'What if I need to reschedule or cancel my appointment?',
      a: `You can reschedule or cancel directly from your private My Sessions portal anytime up to ${scheduling.cancellationNoticeHours ?? 24} hours before your session, and your old slot is automatically freed.`,
    },
  ];

  root.appendChild(
    el('section', { className: 'section-compact' }, [
      el('div', { className: 'container' }, [
        el('div', { className: 'section-header' }, [
          el('span', { className: 'eyebrow', text: 'Questions & Answers' }),
          el('h2', { text: 'Before your first session' }),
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

  return { node: root };
}
