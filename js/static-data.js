/**
 * Static fallback data & base-path asset resolver for GitHub Pages hosting.
 *
 * When running against the local/cloud Python server (server.py), live data
 * comes from GET /api/practice. When hosted statically on GitHub Pages (where
 * /api/* is unavailable), the app seamlessly uses this bundled data so Home,
 * Meet Nilofer, Book Session (GPay + live Google Calendar embed), and
 * Mindfulness Extras work end-to-end.
 */

const APP_BASE_URL = new URL('../', import.meta.url);

/**
 * Returns the app's base pathname with trailing slash, e.g. "/" or "/nymphaea-mind/".
 */
export function getBasePath() {
  return APP_BASE_URL.pathname.endsWith('/')
    ? APP_BASE_URL.pathname
    : `${APP_BASE_URL.pathname}/`;
}

/**
 * Resolves a relative asset path (e.g. "assets/emblem.jpg") against the app root.
 */
export function assetUrl(relativePath) {
  const clean = String(relativePath || '').replace(/^\/+/, '');
  return new URL(clean, APP_BASE_URL).pathname;
}

export const STATIC_PRACTICE_DATA = {
  staticMode: true,
  profile: {
    practitioner_name: 'Nilofer Zafar',
    display_name: 'Nilofer',
    practice_name: 'Nymphaea Mind',
    headline: 'Psychotherapist · MA Psychology (Clinical)',
    credentials: 'MA Psychology (Clinical)',
    location: 'Online · Google Meet',
    linkedin_url: 'https://www.linkedin.com/in/nilofer-z-825605184/',
    languages: ['English'],
    philosophy_quote:
      'Like a water lily rising calmly through still water, healing does not require erasing where you have been—it asks only for steady light, safety, and space to unfold.',
    intro_summary:
      "Nymphaea Mind is Nilofer Zafar's private mental health practice—a grounded, trauma-informed space for individual therapy, couples work, and clinical supervision for early-career therapists.",
    bio_paragraphs: [
      "Starting therapy can feel vulnerable, especially when you are carrying anxiety, low moods, relationship strain, grief, or the lingering impact of trauma. With a Master's degree in Clinical Psychology (MA Psychology), I founded Nymphaea Mind to offer a warm, unhurried therapeutic space where you are met with genuine respect and clinical depth.",
      'My work draws from Person-Centred Therapy, Cognitive Behavioural Therapy (CBT), Dialectical Behavioural Therapy (DBT), and Trauma-Informed Therapy. Together, we tailor sessions to your emotional pace—exploring patterns with curiosity while building practical, grounded skills for everyday life.',
      'Whether you are seeking individual support, navigating relationship dynamics as a couple, or looking for reflective 1-on-1 supervision as an early-career therapist, all sessions are held online via Google Meet in a warm, confidential setting.',
    ],
    approaches: [
      {
        title: 'Person-Centred Therapy',
        description:
          'A collaborative, non-judgmental relationship grounded in empathy, authenticity, and unconditional positive regard—honoring your autonomy and lived voice.',
      },
      {
        title: 'Cognitive Behavioural Therapy (CBT)',
        description:
          'Structured, evidence-based exploration of how thoughts, emotions, and patterns interact, helping you interrupt anxious loops, OCD cycles, and self-criticism.',
      },
      {
        title: 'Dialectical Behavioural Therapy (DBT)',
        description:
          'Practical tools for emotional regulation, distress tolerance, mindfulness, and interpersonal effectiveness when feelings feel intense or overwhelming.',
      },
      {
        title: 'Trauma-Informed Therapy',
        description:
          'Paced, nervous-system-aware work focused on emotional safety, agency, grief processing, and healing without pushing past your window of tolerance.',
      },
    ],
    specialties: [
      'Anxiety',
      'Depression, sadness & low moods',
      'Relationship concerns, attachment patterns & break-ups',
      'Self-esteem, self-worth & self-criticism',
      'Life transitions, identity & adjustment',
      'Grief, loss & significant changes',
      'Obsessive Compulsive Disorder (OCD)',
    ],
    core_specializations: [
      'Anxiety',
      'Depression',
      'Relationship concerns',
      'Grief, loss and Trauma',
    ],
    credentials_timeline: [
      {
        period: 'Qualification',
        title: 'MA Psychology (Clinical)',
        detail:
          "Master's training in Clinical Psychology, psychopathology, psychological assessment, and evidence-based psychotherapeutic interventions.",
      },
      {
        period: 'Private Practice',
        title: 'Founder & Psychotherapist — Nymphaea Mind',
        detail:
          'Providing Individual Therapy (50 min), Couples Therapy (1 hr 15 min), and 1-on-1 Clinical Supervision for early-career therapists.',
      },
      {
        period: 'Modalities',
        title: 'Integrative Evidence-Based Practice',
        detail:
          'Person-Centred Therapy, Cognitive Behavioural Therapy (CBT), Dialectical Behavioural Therapy (DBT), and Trauma-Informed Therapy.',
      },
    ],
    session_fee_note:
      'All session fees are displayed transparently in Indian Rupees (₹) and USD ($) before booking. Payments for Indian clients are accepted via Google Pay (GPay); USD placeholder rates are listed for international reference.',
    gpay_upi_id: 'konain008@okicici',
    gpay_payee_name: 'Nilofer Zafar — Nymphaea Mind',
    payment_methods: [
      {
        id: 'gpay',
        label: 'Google Pay (GPay)',
        detail:
          'Pay securely via Google Pay (GPay) and submit your GPay Transaction / UTR ID to confirm your booking. Sessions are confirmed once payment is received.',
      },
    ],
    payment_confirmation_policy:
      'Complete your payment via Google Pay (GPay) and enter your GPay Transaction / UTR ID alongside your live Google Calendar booking. Your appointment and Google Meet invite are finalized once your GPay payment has been received and verified.',
    confidentiality_policy: {
      title: 'Confidentiality Document, Informed Consent & Practice Terms',
      summary:
        'Your privacy and psychological safety are foundational to therapy at Nymphaea Mind. Please review how confidentiality, scheduling, and cancellations work before confirming.',
      sections: [
        {
          heading: '1. Confidentiality & Privacy',
          body: 'Everything you share in therapy—including your identity, attendance, and session discussions—is held in strict professional confidence. Pre-session notes and contact details are kept strictly private, and Google Calendar invites & reminders intentionally omit sensitive clinical details.',
        },
        {
          heading: '2. Ethical & Legal Limits to Confidentiality',
          body: 'Confidentiality may only be limited in rare situations required by ethics or law: (a) if there is an imminent risk of serious harm to yourself or another person, (b) suspected abuse or neglect of a child or vulnerable adult, or (c) when disclosure is explicitly required by a valid court order. Whenever safe and possible, any necessary step will be discussed with you transparently.',
        },
        {
          heading: '3. Payment, Cancellations & Rescheduling Policy',
          body: 'Session fees are displayed clearly prior to booking. Appointments may be rescheduled or cancelled with at least 24 hours advance notice without penalty. Late cancellations (under 24 hours) or missed sessions may be subject to the full session fee unless due to an unforeseen emergency.',
        },
        {
          heading: '4. Non-Emergency Care Notice',
          body: 'Scheduled outpatient therapy and online booking are not crisis or emergency services. If you are experiencing an immediate crisis or thoughts of self-harm, please reach out to local emergency services or a 24/7 crisis helpline right away.',
        },
      ],
    },
    client_reviews: [
      {
        quote:
          'Nilofer creates a space where I never felt rushed or judged. Working through my anxiety and attachment patterns with her has genuinely changed how I show up in my relationships.',
        author: 'A. M.',
        context: 'Individual Therapy Client · Online',
      },
      {
        quote:
          'We came to couples therapy feeling stuck in the same arguments. Nilofer helped both of us feel heard and gave us practical tools we actually use between sessions.',
        author: 'R. & S.',
        context: 'Couples Therapy Clients · 75-min Sessions',
      },
      {
        quote:
          'Her 1-on-1 clinical supervision gave me the confidence, case-formulation clarity, and trauma-informed lens I needed in my early years as a therapist.',
        author: 'K. D.',
        context: 'Early-Career Therapist · Clinical Supervision',
      },
    ],
    faqs: [
      {
        q: 'What happens in the first session?',
        a: 'Your first session is a gentle, unhurried conversation focused on understanding what brings you to therapy, relevant background context, and what you hope feels different. We also review confidentiality, answer your questions, and collaboratively decide on a pace and approach that feels right for you.',
      },
      {
        q: 'Do I need to know exactly what I want to talk about?',
        a: "Not at all. Many clients arrive feeling overwhelmed, unsure where to start, or simply knowing that something feels heavy. We can begin wherever you are—and even 'I don't know where to begin' is a completely valid starting point.",
      },
      {
        q: 'How long is each session?',
        a: 'Individual therapy sessions are 50 minutes, Couples Therapy sessions are 1 hour and 15 minutes (75 minutes), and 1-on-1 Supervision sessions for early-career therapists are 50 minutes.',
      },
      {
        q: 'How often should I attend therapy?',
        a: 'Most clients begin with weekly sessions to build steadiness and momentum, then move to bi-weekly or maintenance check-ins as things feel more grounded. Frequency is always decided collaboratively based on your goals and capacity.',
      },
      {
        q: 'How are sessions conducted?',
        a: 'All therapy and supervision sessions are conducted online via Google Meet so you can join comfortably from your own private space.',
      },
      {
        q: 'What platform is used for sessions?',
        a: 'All sessions are held via Google Meet, with a unique, private meeting link automatically generated and linked through Google Calendar once your appointment is confirmed.',
      },
      {
        q: 'How much does therapy cost, and how do I pay?',
        a: 'The exact session fee in Rupees (₹) and USD ($) is shown transparently in the Services section and before you book. Payments are accepted via Google Pay (GPay). Once you submit your GPay Transaction ID, your payment reference is recorded and your booking is confirmed upon payment receipt.',
      },
      {
        q: 'What is the cancellation and rescheduling policy?',
        a: "You can reschedule or cancel with at least 24 hours' advance notice using the instructions in your confirmation email so the slot can be opened for someone else. Changes made with less than 24 hours' notice may be billed at the session rate.",
      },
      {
        q: 'Is what I share confidential?',
        a: 'Yes. Everything shared in sessions and through your booking form is treated with strict clinical confidentiality, and automated calendar invites and reminders never include clinical details.',
      },
      {
        q: 'Are there situations where confidentiality may need to be limited?',
        a: 'Yes, in line with clinical ethics and legal obligations, confidentiality may be limited only if there is imminent risk of serious harm to yourself or someone else, suspected abuse or neglect of a child or vulnerable adult, or a legally binding court order.',
      },
      {
        q: 'What if I am in crisis or need urgent help?',
        a: 'Nymphaea Mind is an outpatient private practice and cannot provide 24/7 crisis or emergency intervention. If you are in immediate distress or unsafe, please contact emergency services right away: call Tele-MANAS (14416 / 1-800-891-4416) or Kiran (1800-599-0019), or visit your nearest emergency room.',
      },
      {
        q: 'How do I know whether this therapist is the right fit?',
        a: "Therapeutic fit matters deeply. You can explore Nilofer's background, modalities (Person-Centred, CBT, DBT, Trauma-Informed), and client reflections here, and use your first session to notice whether you feel heard, respected, and comfortable—with zero obligation to continue if it doesn't feel like the right match.",
      },
    ],
  },
  services: [
    {
      id: 1,
      slug: 'individual-therapy',
      name: 'Individual Therapy',
      duration_minutes: 50,
      fee_display: '₹2,000 / $145 · 50 min',
      description:
        'One-on-one 50-minute online psychotherapy via Google Meet tailored to anxiety, depression, relationship concerns, self-esteem, life transitions, grief, trauma, and OCD using Person-Centred, CBT, DBT, and Trauma-Informed approaches.',
      allows_telehealth: 1,
      allows_in_person: 0,
      active: 1,
      sort_order: 1,
    },
    {
      id: 2,
      slug: 'couples-therapy',
      name: 'Couples Therapy',
      duration_minutes: 75,
      fee_display: '₹3,000 / $215 · 1 hr 15 min',
      description:
        'Dedicated 1 hour 15 minute online relational therapy via Google Meet for partners navigating communication cycles, attachment patterns, trust, transitions, or emotional disconnection in a balanced, non-blaming space.',
      allows_telehealth: 1,
      allows_in_person: 0,
      active: 1,
      sort_order: 2,
    },
    {
      id: 3,
      slug: 'supervision-session',
      name: 'Supervision Session (1-on-1)',
      duration_minutes: 50,
      fee_display: '₹1,800 / $165 · 50 min',
      description:
        'Individual online clinical supervision via Google Meet for early-career therapists focusing on case formulation, ethical decision-making, therapeutic presence, and trauma-informed practice development.',
      allows_telehealth: 1,
      allows_in_person: 0,
      active: 1,
      sort_order: 3,
    },
  ],
  scheduling: {
    timezone: 'Asia/Kolkata',
    bufferMinutes: 15,
    minNoticeHours: 4,
    maxAdvanceDays: 60,
    cancellationNoticeHours: 24,
    slotIntervalMinutes: 30,
  },
  googleCalendar: {
    appointmentScheduleUrl: 'https://calendar.app.google/UC29q9EmHEpd1AXb6',
    appointmentEmbedUrl:
      'https://calendar.google.com/calendar/appointments/schedules/AcZssZ3tjlaZXhT0uE7nGQclIKe05dqRd0TTRR2-k91OZpTgKhZb0YQxLJ_8EokrsO3aQWIdZGlfnM8b?gv=true',
    defaultSessionPlatform: 'Google Meet',
  },
};
