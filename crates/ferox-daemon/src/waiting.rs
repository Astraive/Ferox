use std::{
    collections::VecDeque,
    time::{Duration, Instant},
};

use ferox_core::{Digest, Plan};

/// How long a plan waits for a yes. Asking for the same one again begins this anew.
const VALIDITY: Duration = Duration::from_secs(15 * 60);
/// How many plans of one user wait. The oldest makes place for a new one.
const PER_USER: usize = 16;
/// How many wait together. All administrators have far fewer, so one of them always finds a place.
const TOGETHER: usize = 256;

/// The plans that nobody has said yes to yet, the oldest first. Only in memory: after a restart
/// everybody has to ask again.
#[derive(Default)]
pub struct Waiting(VecDeque<Entry>);

struct Entry {
    plan: Plan,
    since: Instant,
    /// Whether an administrator asked for it. Only the others make place for one.
    is_privileged: bool,
}

#[derive(Debug, PartialEq, Eq)]
pub struct Full;

impl Waiting {
    /// Without a place, an ordinary user has to come back later. An administrator gets the one of
    /// the oldest plan of an ordinary user, so that nobody can keep root out.
    pub fn keep(&mut self, plan: Plan, is_privileged: bool, now: Instant) -> Result<(), Full> {
        self.forget_old(now);
        self.0.retain(|entry| entry.plan != plan);
        let requester = &plan.proposal().requester;
        let is_own = |entry: &Entry| entry.plan.proposal().requester == *requester;
        let mut own = (0..self.0.len()).filter(|&place| is_own(&self.0[place]));
        let place = own.next().filter(|_| own.count() + 1 >= PER_USER);
        if let Some(place) = place {
            self.0.remove(place);
        } else if self.0.len() >= TOGETHER {
            let ordinary = self.0.iter().position(|entry| !entry.is_privileged);
            let place = ordinary.filter(|_| is_privileged).ok_or(Full)?;
            self.0.remove(place);
        }
        self.0.push_back(Entry {
            plan,
            since: now,
            is_privileged,
        });
        Ok(())
    }

    pub fn find(&mut self, fingerprint: &Digest, now: Instant) -> Option<Plan> {
        self.forget_old(now);
        let entry = self
            .0
            .iter()
            .find(|entry| entry.plan.fingerprint() == fingerprint);
        entry.map(|entry| entry.plan.clone())
    }

    /// Takes a plan out, so that nobody else can carry it out as well.
    pub fn take(&mut self, plan: &Plan, now: Instant) -> bool {
        self.forget_old(now);
        let place = self.0.iter().position(|entry| entry.plan == *plan);
        place.and_then(|place| self.0.remove(place)).is_some()
    }

    fn forget_old(&mut self, now: Instant) {
        self.0
            .retain(|entry| now.duration_since(entry.since) < VALIDITY);
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use ferox_core::{Actor, Effect, EffectKind, Proposal, Provider, Target};

    /// A plan of its own for each user and number.
    fn plan(uid: u32, number: usize) -> Plan {
        Proposal {
            summary: "Install a package".into(),
            requester: Actor::User { uid },
            target: Target {
                root: "fixture".parse().unwrap(),
                generation: "1".parse().unwrap(),
            },
            provider: Provider {
                name: "fixture".parse().unwrap(),
                major: 1,
                minor: 0,
            },
            policy: "1".parse().unwrap(),
            source: None,
            effects: [Effect {
                kind: EffectKind::Package,
                subject: format!("package-{number}"),
                before: None,
                after: Some("1".to_owned()),
            }]
            .into(),
            unknown_effects: vec![],
            limitations: vec![],
        }
        .freeze()
        .unwrap()
    }

    /// Sixteen ordinary users with sixteen plans each.
    fn full(now: Instant) -> Waiting {
        let mut waiting = Waiting::default();
        for uid in 1000..1016 {
            for number in 0..PER_USER {
                waiting.keep(plan(uid, number), false, now).unwrap();
            }
        }
        assert_eq!(waiting.0.len(), TOGETHER);
        waiting
    }

    #[test]
    fn an_administrator_gets_a_place_and_an_ordinary_user_does_not() {
        let now = Instant::now();
        let mut waiting = full(now);
        assert_eq!(waiting.keep(plan(2000, 0), false, now), Err(Full));
        for number in 0..=PER_USER {
            waiting.keep(plan(0, number), true, now).unwrap();
        }
        assert_eq!(waiting.0.len(), TOGETHER);
        // The oldest ones of others went, and after the sixteenth the oldest of root.
        let mut is_there = |plan: Plan| waiting.find(plan.fingerprint(), now).is_some();
        assert!(!is_there(plan(1000, PER_USER - 1)));
        assert!(is_there(plan(1001, 0)));
        assert!(!is_there(plan(0, 0)));
        assert!(is_there(plan(0, 1)));
        assert!(is_there(plan(0, PER_USER)));

        // A user with a full share still replaces only the own ones.
        waiting.keep(plan(1015, PER_USER), false, now).unwrap();
        assert!(!waiting.take(&plan(1015, 0), now));
        assert!(waiting.take(&plan(1001, 0), now));
        assert!(!waiting.take(&plan(1001, 0), now));
    }

    #[test]
    fn a_plan_does_not_wait_for_ever() {
        let begin = Instant::now();
        let mut waiting = full(begin);
        let later = begin + VALIDITY - Duration::from_secs(1);
        // Asked for again, so it waits longer than the others.
        waiting.keep(plan(1000, 0), false, later).unwrap();
        assert!(waiting.find(plan(1000, 1).fingerprint(), later).is_some());
        let end = begin + VALIDITY;
        assert!(waiting.find(plan(1000, 1).fingerprint(), end).is_none());
        assert!(!waiting.take(&plan(1001, 0), end));
        waiting.keep(plan(2000, 0), false, end).unwrap();
        assert_eq!(waiting.0.len(), 2);
        assert!(waiting.take(&plan(1000, 0), end));
    }
}
