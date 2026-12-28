use std::io::{self, Write};

use ferox_api::{Diagnosis, Entry, History, NextStep, Stage};
use ferox_core::{
    Actor, Effect, EffectKind, Fact, Firmware, Image, ImageOrigin, Plan, Status, Storage,
};

/// One line for each part. The first word after the name says how much is known.
pub fn status(status: &Status, output: &mut impl Write) -> io::Result<()> {
    let mut line = |name: &str, fact: String| writeln!(output, "{name:<9} {fact}");
    line(
        "kernel",
        describe(&status.kernel, |kernel| {
            format!("{} on {}", kernel.release, kernel.architecture)
        }),
    )?;
    line("image", describe(&status.image, image))?;
    line("firmware", describe(&status.firmware, firmware))?;
    line("storage", describe(&status.storage, storage))?;
    for component in &status.components {
        line(
            &component.name,
            describe(&component.version, ToString::to_string),
        )?;
    }
    Ok(())
}

fn describe<T>(fact: &Fact<T>, known: impl Fn(&T) -> String) -> String {
    match fact {
        Fact::Known { value } => known(value),
        Fact::Unavailable { reason } => format!("unavailable: {reason}"),
        Fact::Unknown { reason } => format!("unknown: {reason}"),
    }
}

fn image(image: &Image) -> String {
    let build = describe(&image.build, |build| {
        let origin = match build.origin {
            ImageOrigin::Live => "live from",
            ImageOrigin::Installed => "installed from",
        };
        format!("{origin} build {}", build.identity)
    });
    let version = match &image.version {
        Fact::Known { value } => value.clone(),
        version => format!("version {}", describe(version, String::clone)),
    };
    format!("{} {version}, {build}", image.name)
}

fn firmware(firmware: &Firmware) -> String {
    match firmware {
        Firmware::Bios => "BIOS".to_owned(),
        Firmware::Uefi { secure_boot } => {
            let state = describe(secure_boot, |&on| if on { "on" } else { "off" }.to_owned());
            format!("UEFI, Secure Boot {state}")
        }
    }
}

fn storage(storage: &Storage) -> String {
    const MIB: u64 = 1 << 20;
    let Storage {
        file_system,
        source,
        subtree,
        read_only,
        size_bytes,
        available_bytes,
    } = storage;
    let access = if *read_only { "read-only, " } else { "" };
    format!(
        "{file_system} on {source} at {subtree}, {access}{} of {} MiB available",
        available_bytes / MIB,
        size_bytes / MIB
    )
}

/// One line for each operation, the newest first.
pub fn history(history: &History, output: &mut impl Write) -> io::Result<()> {
    for problem in &history.damaged {
        writeln!(output, "damaged, and stops every change: {problem}")?;
    }
    for entry in &history.entries {
        let Entry {
            operation,
            root,
            summary,
            stage: at_stage,
            at,
        } = entry;
        writeln!(
            output,
            "{operation}  {at:.0}  {:<21}  {root}: {summary}",
            stage(*at_stage)
        )?;
    }
    if history.entries.is_empty() {
        writeln!(output, "There is no operation that you can see.")?;
    }
    if let (true, Some(last)) = (history.more, history.entries.last()) {
        writeln!(output, "There are older ones: --before {}", last.operation)?;
    }
    if history.hidden > 0 {
        writeln!(
            output,
            "{} of other users are only shown to root.",
            history.hidden
        )?;
    }
    Ok(())
}

pub fn plan(plan: &Plan, output: &mut impl Write) -> io::Result<()> {
    let proposal = plan.proposal();
    writeln!(output, "{} on `{}`", proposal.summary, proposal.target.root)?;
    writeln!(output, "asked by   {}", actor(&proposal.requester))?;
    if let Some(source) = &proposal.source {
        writeln!(
            output,
            "source     {} as of {}",
            source.name, source.snapshot
        )?;
    }
    for Effect {
        kind,
        subject,
        before,
        after,
    } in &proposal.effects
    {
        writeln!(
            output,
            "{}",
            change(*kind, subject, before.as_ref(), after.as_ref())
        )?;
    }
    for limitation in &proposal.limitations {
        writeln!(output, "note       {limitation}")?;
    }
    if !proposal.unknown_effects.is_empty() {
        for unknown in &proposal.unknown_effects {
            writeln!(output, "unknown    {unknown}")?;
        }
        return writeln!(
            output,
            "Nobody can say yes to a plan with an unknown effect."
        );
    }
    let mut kinds: Vec<_> = proposal
        .effects
        .iter()
        .map(|effect| effect.kind.as_str())
        .collect();
    kinds.dedup();
    writeln!(
        output,
        "Nothing has changed. To do exactly this, as root:\n  feroxctl approve {} --allow {}",
        plan.fingerprint(),
        kinds.join(" ")
    )
}

pub fn diagnosis(diagnosis: &Diagnosis, output: &mut impl Write) -> io::Result<()> {
    let entry = &diagnosis.entry;
    writeln!(
        output,
        "{} on `{}`: {}",
        entry.summary,
        entry.root,
        stage(entry.stage)
    )?;
    writeln!(output, "operation  {}", entry.operation)?;
    writeln!(output, "asked by   {}", actor(&diagnosis.requester))?;
    let approver = actor(&diagnosis.approver);
    writeln!(
        output,
        "approved   by {approver} at {:.0}",
        diagnosis.approved_at
    )?;
    writeln!(output, "last       {:.0}", entry.at)?;
    if let Some(checkpoint) = &diagnosis.checkpoint {
        writeln!(output, "checkpoint {checkpoint}")?;
    }
    for effect in &diagnosis.approved {
        let is_there = diagnosis
            .observed
            .as_ref()
            .map(|there| there.contains(effect));
        let state = match is_there {
            Some(true) => "done",
            Some(false) => "not done",
            None => "unknown",
        };
        let change = change(
            effect.kind,
            effect.subject.as_str(),
            effect.before.as_ref(),
            effect.after.as_ref(),
        );
        writeln!(output, "{change}: {state}")?;
    }
    let others = diagnosis.observed.iter().flatten();
    for effect in others.filter(|effect| !diagnosis.approved.contains(effect)) {
        let change = change(
            effect.kind,
            effect.subject.as_str(),
            effect.before.as_ref(),
            effect.after.as_ref(),
        );
        writeln!(output, "{change}: not approved, and there")?;
    }
    if let Some(message) = &diagnosis.message {
        writeln!(output, "message    {message}")?;
    }
    for limitation in &diagnosis.limitations {
        writeln!(output, "note       {limitation}")?;
    }
    match diagnosis.next {
        None => Ok(()),
        Some(NextStep::PlanAgain) => writeln!(
            output,
            "Nothing has changed. Another try is a new `feroxctl preview` and a new yes."
        ),
        Some(NextStep::LookAndReconcile) => writeln!(
            output,
            "If it no longer runs, `{}` takes no change until somebody has looked at it.\n\
             Look at what is there, repair it with its own tools, and then, as root:\n  \
             feroxctl reconcile {} --note \"what you saw or did\"",
            entry.root, entry.operation
        ),
    }
}

fn stage(stage: Stage) -> &'static str {
    match stage {
        Stage::Open => "still running or lost",
        Stage::Committed => "done",
        Stage::Unchanged => "not done",
        Stage::Partial => "partly done",
        Stage::Reconciled => "looked at",
    }
}

fn actor(actor: &Actor) -> String {
    match actor {
        Actor::User { uid } => format!("user {uid}"),
        Actor::Service { name } => format!("service {name}"),
    }
}

fn change<T: ToString>(
    kind: EffectKind,
    subject: &str,
    before: Option<&T>,
    after: Option<&T>,
) -> String {
    let state = |state: Option<&T>| state.map_or("absent".to_owned(), T::to_string);
    format!(
        "{:<10} {subject}: {} -> {}",
        kind.as_str(),
        state(before),
        state(after)
    )
}
