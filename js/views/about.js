import { assetUrl } from '../static-data.js';
import { el, safeHttpsUrl, svgIcon } from '../ui.js';

export function renderAboutView(ctx) {
  const { practice, navigate } = ctx;
  const profile = practice.profile;
  const scheduling = practice.scheduling || {};
  const safeLinkedIn = safeHttpsUrl(profile.linkedin_url);

  const root = el('div', { className: 'view-about' });

  // ---- Intro Split Hero ----
  root.appendChild(
    el('section', { className: 'section-compact' }, [
      el('div', { className: 'container' }, [
        el('div', { className: 'nilofer-feature-grid' }, [
          el('div', { className: 'practice-photo-frame' }, [
            el('img', {
              src: assetUrl('assets/nilofer-portrait.jpg'),
              alt: `Portrait of ${profile.practitioner_name}, ${profile.credentials}`,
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
              el('span', { className: 'badge badge-accent', text: profile.credentials }),
              el('span', { className: 'badge', text: profile.location }),
              ...(profile.languages || ['English']).map((lang) =>
                el('span', { className: 'badge', text: `Language: ${lang}` })
              ),
            ]),
            el('blockquote', { className: 'quote-block', text: `“${profile.philosophy_quote}”` }),
            el('div', { className: 'btn-row mt-md' }, [
              el('button', {
                type: 'button',
                className: 'btn btn-primary btn-lg',
                text: `Schedule with ${profile.display_name}`,
                onClick: () => navigate('/schedule'),
              }),
              safeLinkedIn
                ? el(
                    'a',
                    {
                      href: safeLinkedIn,
                      target: '_blank',
                      rel: 'noopener noreferrer',
                      className: 'btn btn-secondary btn-lg',
                    },
                    ['View Full LinkedIn Profile ', svgIcon('external', 16)]
                  )
                : null,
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

  // ---- Therapy Modalities ----
  root.appendChild(
    el('section', { className: 'section-compact' }, [
      el('div', { className: 'container' }, [
        el('div', { className: 'section-header' }, [
          el('span', { className: 'eyebrow', text: 'Therapy Modalities' }),
          el('h2', { text: 'Clinical approaches I integrate' }),
        ]),
        el(
          'div',
          { className: 'grid-2' },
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

  // ---- Areas I Work With + Fees & Payment Methods ----
  root.appendChild(
    el('section', { className: 'section-compact' }, [
      el('div', { className: 'container grid-2' }, [
        el('div', { className: 'surface-card-soft' }, [
          el('span', { className: 'eyebrow', text: 'Areas I Work With' }),
          el('h2', { text: 'What clients often bring to sessions' }),
          el('p', {
            text:
              'You never need a neat label to start therapy. These are the core themes Nilofer regularly supports clients through:',
          }),
          el(
            'div',
            { className: 'chip-list mt-md' },
            (profile.specialties || []).map((spec) => el('span', { className: 'chip', text: spec }))
          ),
        ]),

        el('div', { className: 'surface-card-soft' }, [
          el('span', { className: 'eyebrow', text: 'Fees, Payments & Terms' }),
          el('h2', { text: 'Transparent care & flexible options' }),
          el('p', { text: profile.session_fee_note }),
          el('div', { className: 'divider' }),
          el('p', { text: profile.payment_confirmation_policy }),
          el('p', {
            className: 'form-hint mt-sm',
            text: `Standard scheduling policies: at least ${scheduling.minNoticeHours ?? 4} hours advance booking, ${scheduling.cancellationNoticeHours ?? 24}-hour notice for online rescheduling, and ${scheduling.bufferMinutes ?? 15}-minute breaks between sessions.`,
          }),
          el('div', { className: 'btn-row mt-md' }, [
            el('button', {
              type: 'button',
              className: 'btn btn-primary',
              text: 'View Calendar & Fees',
              onClick: () => navigate('/schedule'),
            }),
          ]),
        ]),
      ]),
    ])
  );

  // ---- Background & Credentials Timeline ----
  root.appendChild(
    el('section', { className: 'section-compact' }, [
      el('div', { className: 'container' }, [
        el('div', { className: 'section-header' }, [
          el('span', { className: 'eyebrow', text: 'Background & Experience' }),
          el('h2', { text: 'Qualifications & clinical journey' }),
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
          safeLinkedIn
            ? el(
                'a',
                {
                  href: safeLinkedIn,
                  target: '_blank',
                  rel: 'noopener noreferrer',
                  className: 'btn btn-secondary',
                },
                ['Open Nilofer’s LinkedIn Profile ', svgIcon('external', 15)]
              )
            : null,
        ]),
      ]),
    ])
  );

  // ---- Full 13-Question FAQ Accordion from Profile ----
  const faqs = profile.faqs || [];
  root.appendChild(
    el('section', { className: 'section-compact' }, [
      el('div', { className: 'container' }, [
        el('div', { className: 'section-header' }, [
          el('span', { className: 'eyebrow', text: 'Frequently Asked Questions' }),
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
