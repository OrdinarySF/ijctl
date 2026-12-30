//! Select one build entry point. The IntelliJ importer, not the CLI, evaluates it.
use super::{present, Result};
use std::path::{Path, PathBuf};

pub(super) const MAVEN: &str = "pom.xml";
pub(super) const JPS: &str = ".idea/modules.xml";
const SETTINGS: [&str; 2] = ["settings.gradle", "settings.gradle.kts"];
const BUILD: [&str; 2] = ["build.gradle", "build.gradle.kts"];

pub(super) fn marker(root: &Path) -> Result<Option<&'static str>> {
    for name in [MAVEN]
        .into_iter()
        .chain(BUILD)
        .chain(SETTINGS)
        .chain([JPS])
    {
        if present(&root.join(name))? {
            return Ok(Some(name));
        }
    }
    Ok(None)
}

pub(super) fn entry(root: &Path) -> Result<&'static str> {
    let name = marker(root)?
        .ok_or("Expected pom.xml, Gradle build/settings or .idea/modules.xml in IJCTL_PROJECT")?;
    if !root.join(name).symlink_metadata()?.is_file()
        || (name == JPS && root.join(".idea").is_symlink())
    {
        return Err(format!("Expected an unlinked {name} in IJCTL_PROJECT").into());
    }
    Ok(name)
}

pub(super) fn discover(start: &Path) -> Result<Option<PathBuf>> {
    let mut nearest = None;
    for dir in start.ancestors() {
        // Maven reactors use consecutive parent POMs. A Gradle subproject can
        // be several directories below its settings file, with no parent builds.
        if present(&dir.join(MAVEN))? {
            if nearest.is_some() {
                break;
            }
            let mut root = dir;
            while !present(&root.join(".git"))? {
                let Some(parent) = root.parent() else { break };
                if !present(&parent.join(MAVEN))? {
                    break;
                }
                root = parent;
            }
            return Ok(Some(root.to_owned()));
        }
        for name in SETTINGS {
            if present(&dir.join(name))? {
                return Ok(Some(dir.to_owned()));
            }
        }
        if nearest.is_none() && (present(&dir.join(BUILD[0]))? || present(&dir.join(BUILD[1]))?) {
            nearest = Some(dir.to_owned());
        }
        // An IDE directory alone (e.g. workspace.xml) is not a JPS project.
        if nearest.is_none() && present(&dir.join(JPS))? {
            return Ok(Some(dir.to_owned()));
        }
        if present(&dir.join(".git"))? {
            break;
        }
    }
    Ok(nearest)
}
