import { fetchDayAvailability, fetchMonthAvailability } from '../api.js';
import { el, formatShortDate, getBrowserTimezone, svgIcon } from '../ui.js';

function currentYearMonth(tz) {
  const parts = new Intl.DateTimeFormat('en-CA', {
    timeZone: tz,
    year: 'numeric',
    month: '2-digit',
  }).formatToParts(new Date());
  const y = parts.find((p) => p.type === 'year')?.value || String(new Date().getFullYear());
  const m = parts.find((p) => p.type === 'month')?.value || String(new Date().getMonth() + 1).padStart(2, '0');
  return `${y}-${m}`;
}

function nextMonthStr(ym) {
  const [y, m] = ym.split('-').map(Number);
  return m === 12 ? `${y + 1}-01` : `${y}-${String(m + 1).padStart(2, '0')}`;
}

export function renderHomeView(ctx) {
  const { practice, navigate } = ctx;
  const profile = practice.profile;
  const services = practice.services || [];
  const root = el('div', { className: 'view-home' });

  // ---- Hero Section ----
  const nextSlotValue = el('span', {
    className: 'floating-slot-value',
    text: 'Checking live availability…',
  });

  const heroSection = el('section', { className: 'hero-section' }, [
    el('div', { className: 'container hero-grid' }, [
      el('div', { className: 'hero-text' }, [
        el('span', { className: 'eyebrow', text: `${profile.practice_name} · Private Mental Health Practice` }),
        el('h1', { className: 'hero-title' }, [
          'A calm place to begin ',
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
            text: 'Schedule Therapy',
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
          el('span', { className: 'hero-trust-item' }, [svgIcon('lock', 15), 'Encrypted private intake']),
          el('span', { className: 'hero-trust-item' }, [svgIcon('video', 15), 'Telehealth & in-person']),
          el('span', { className: 'hero-trust-item' }, [svgIcon('calendar', 15), 'Real-time online booking']),
        ]),
      ]),

      el('div', { className: 'hero-visual' }, [
        el('div', { className: 'hero-image-frame' }, [
          el('img', {
            src: '/assets/hero-sanctuary.jpg',
            alt: 'Calm morning pond with ivory water lilies reflecting gentle light',
            className: 'hero-image',
          }),
        ]),
        el('div', { className: 'floating-slot-card' }, [
          el('span', { className: 'floating-pulse', 'aria-hidden': 'true' }),
          el('div', {}, [
            el('span', { className: 'floating-slot-label', text: 'Next Open Session' }),
            nextSlotValue,
          ]),
        ]),
      ]),
    ]),
  ]);
  root.appendChild(heroSection);

  // Load real next open slot asynchronously
  const firstService = services[0];
  if (firstService) {
    const tz = getBrowserTimezone(practice.scheduling?.timezone || 'America/New_York');
    const ym1 = currentYearMonth(tz);
    fetchMonthAvailability({ serviceId: firstService.id, month: ym1, tz })
      .then(async (res) => {
        let days = Object.keys(res.availableDays || {}).sort();
        if (days.length === 0) {
          const resNext = await fetchMonthAvailability({
            serviceId: firstService.id,
            month: nextMonthStr(ym1),
            tz,
          });
          days = Object.keys(resNext.availableDays || {}).sort();
        }
        if (days.length === 0) {
          nextSlotValue.textContent = 'View calendar for open dates';
          return;
        }
        const dayRes = await fetchDayAvailability({
          serviceId: firstService.id,
          date: days[0],
          tz,
        });
        const firstSlot = (dayRes.slots || [])[0];
        if (firstSlot) {
          nextSlotValue.textContent = `${formatShortDate(days[0])} at ${firstSlot.localLabel}`;
        } else {
          nextSlotValue.textContent = formatShortDate(days[0]);
        }
      })
      .catch(() => {
        nextSlotValue.textContent = 'Openings available online';
      });
  } else {
    nextSlotValue.textContent = 'Openings available online';
  }

  // ---- What Is Nymphaea Mind? ----
  root.appendChild(
    el('section', { className: 'section' }, [
      el('div', { className: 'container' }, [
        el('div', { className: 'section-header' }, [
          el('span', { className: 'eyebrow', text: 'What Is Nymphaea Mind?' }),
          el('h2', { text: 'Grounded mental health care, inspired by stillness and resilience.' }),
          el('p', {
            className: 'lead',
            text:
              'Named after Nymphaea—the water lily that roots steadily beneath the surface and opens calmly toward light—Nymphaea Mind is Nilofer’s private therapy practice built around warmth, clarity, and evidence-informed care.',
          }),
        ]),
        el('div', { className: 'grid-3' }, [
          el('article', { className: 'surface-card pillar-card' }, [
            el('span', { className: 'pillar-num', text: '01' }),
            el('h3', { text: 'Unhurried Individual Therapy' }),
            el('p', {
              text:
                'Private 50- and 80-minute therapy sessions tailored to your emotional pace, personal history, and real-world life transitions—available via secure telehealth or in-person.',
            }),
          ]),
          el('article', { className: 'surface-card pillar-card' }, [
            el('span', { className: 'pillar-num', text: '02' }),
            el('h3', { text: 'Effortless Online Scheduling' }),
            el('p', {
              text:
                'Browse real-time availability in your own timezone, book a complimentary 15-minute intro consultation, download calendar invites, and reschedule securely whenever life shifts.',
            }),
          ]),
          el('article', { className: 'surface-card pillar-card' }, [
            el('span', { className: 'pillar-num', text: '03' }),
            el('h3', { text: 'Support Beyond the Session' }),
            el('p', {
              text:
                'While ongoing therapy with Nilofer is at the heart of Nymphaea Mind, you also have optional guided breathing and grounding exercises available anytime between sessions.',
            }),
          ]),
        ]),
      ]),
    ])
  );

  // ---- Meet Nilofer Editorial Teaser ----
  root.appendChild(
    el('section', { className: 'section-compact' }, [
      el('div', { className: 'container' }, [
        el('div', { className: 'surface-card-soft nilofer-feature-grid' }, [
          el('div', { className: 'practice-photo-frame' }, [
            el('img', {
              src: '/assets/practice-space.jpg',
              alt: 'Warm sunlit therapy consultation corner with linen armchair, tea, and botanicals',
              className: 'practice-photo',
            }),
            el('div', { className: 'monogram-badge' }, [
              el('div', { className: 'monogram-circle', 'aria-hidden': 'true', text: 'NZ' }),
              el('div', {}, [
                el('div', { className: 'monogram-name', text: profile.practitioner_name }),
                el('div', { className: 'monogram-role', text: profile.headline }),
              ]),
            ]),
          ]),

          el('div', {}, [
            el('span', { className: 'eyebrow', text: 'Your Therapist' }),
            el('h2', { text: `Meet ${profile.practitioner_name}` }),
            el('p', { className: 'lead', text: (profile.bio_paragraphs || [])[0] || profile.intro_summary }),
            el('blockquote', { className: 'quote-block', text: `“${profile.philosophy_quote}”` }),
            el(
              'div',
              { className: 'chip-list mb-md' },
              (profile.specialties || []).slice(0, 4).map((sp) => el('span', { className: 'chip', text: sp }))
            ),
            el('div', { className: 'btn-row' }, [
              el('button', {
                type: 'button',
                className: 'btn btn-primary',
                text: `Learn More About ${profile.display_name}`,
                onClick: () => navigate('/about'),
              }),
              el(
                'a',
                {
                  href: profile.linkedin_url,
                  target: '_blank',
                  rel: 'noopener noreferrer',
                  className: 'btn btn-secondary',
                },
                ['View LinkedIn Profile ', svgIcon('external', 15)]
              ),
            ]),
          ]),
        ]),
      ]),
    ])
  );

  // ---- Therapy Services Preview ----
  root.appendChild(
    el('section', { className: 'section' }, [
      el('div', { className: 'container' }, [
        el('div', { className: 'section-header' }, [
          el('span', { className: 'eyebrow', text: 'Therapy Offerings' }),
          el('h2', { text: 'Choose the session that meets you where you are.' }),
          el('p', {
            className: 'lead',
            text:
              'Not sure where to begin? Start with a complimentary 15-minute intro consultation so we can connect with zero pressure.',
          }),
        ]),
        el(
          'div',
          { className: 'grid-2' },
          services.map((svc) => {
            const modalities = [];
            if (svc.allows_telehealth) modalities.push('Telehealth');
            if (svc.allows_in_person) modalities.push('In-Person');

            return el('article', { className: 'surface-card service-card' }, [
              el('div', {}, [
                el('div', { className: 'service-meta-row mb-sm' }, [
                  el('span', { className: 'badge badge-accent', text: `${svc.duration_minutes} min` }),
                  el('span', { className: 'service-fee', text: svc.fee_display }),
                ]),
                el('h3', { text: svc.name }),
                el('p', { text: svc.description }),
              ]),
              el('div', { className: 'service-meta-row' }, [
                el(
                  'div',
                  { className: 'chip-list' },
                  modalities.map((m) => el('span', { className: 'badge', text: m }))
                ),
                el('button', {
                  type: 'button',
                  className: 'btn btn-secondary btn-sm',
                  text: 'Schedule →',
                  onClick: () => navigate('/schedule', { preselectServiceId: svc.id }),
                }),
              ]),
            ]);
          })
        ),
      ]),
    ])
  );

  // ---- How Scheduling Works ----
  root.appendChild(
    el('section', { className: 'section-compact' }, [
      el('div', { className: 'container' }, [
        el('div', { className: 'surface-card-tint' }, [
          el('div', { className: 'section-header' }, [
            el('span', { className: 'eyebrow', text: 'Simple Online Booking' }),
            el('h2', { text: 'How scheduling works' }),
          ]),
          el('div', { className: 'grid-3' }, [
            el('div', {}, [
              el('span', { className: 'pillar-num', text: 'Step 1' }),
              el('h3', { text: 'Pick your session & format' }),
              el('p', { text: 'Choose an intro consultation, intake, or individual session, and select telehealth or in-person.' }),
            ]),
            el('div', {}, [
              el('span', { className: 'pillar-num', text: 'Step 2' }),
              el('h3', { text: 'Choose a real-time slot' }),
              el('p', { text: 'View Nilofer’s live calendar automatically adjusted to your local timezone, with no back-and-forth emails.' }),
            ]),
            el('div', {}, [
              el('span', { className: 'pillar-num', text: 'Step 3' }),
              el('h3', { text: 'Confirm & manage anytime' }),
              el('p', { text: 'Receive instant confirmation, download a calendar invite, and reschedule or cancel privately from My Sessions.' }),
            ]),
          ]),
          el('div', { className: 'btn-row mt-md' }, [
            el('button', {
              type: 'button',
              className: 'btn btn-primary',
              text: 'Open Live Scheduling Calendar',
              onClick: () => navigate('/schedule'),
            }),
            el('button', {
              type: 'button',
              className: 'btn btn-ghost',
              text: 'Already booked? Manage My Sessions →',
              onClick: () => navigate('/my-sessions'),
            }),
          ]),
        ]),
      ]),
    ])
  );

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

  return { node: root };
}
