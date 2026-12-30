//! Only synthetic ZIPs. Neither CI nor `cargo test` fetches or executes JetBrains software.
use super::*;
use std::os::unix::fs::{symlink, DirBuilderExt};
use std::sync::atomic::{AtomicUsize, Ordering};

struct Temp(PathBuf);
impl Temp {
    fn new(name: &str) -> Self {
        let dir = std::env::current_exe()
            .unwrap()
            .parent()
            .unwrap()
            .join(format!("engine test-{}-{name}", std::process::id()));
        fs::DirBuilder::new().mode(0o700).create(&dir).unwrap();
        Self(dir)
    }
}
impl Drop for Temp {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.0).unwrap();
    }
}

#[test]
fn redirects_only_to_the_pinned_cdn_object() {
    let cdn = format!("https://download-cdn.jetbrains.com{PACKAGE}");
    assert!(allowed_redirect(&format!("{cdn}?Signature=abc&Expires=1")));
    let cn = format!("https://download-cdn.clf.jetbrains.com.cn{PACKAGE}");
    assert!(allowed_redirect(&cn));
    assert!(allowed_redirect(&format!("{cn}?Signature=abc&Expires=1")));
    for invalid in [
        cdn.replace("https://", "http://"),
        cdn.replace(".com/", ".com.example/"),
        cn.replace(".com.cn/", ".com.cn.example/"),
        cdn.replace(".com/", ".com@localhost/"),
        format!("{cdn}.other"),
        format!("{cdn}?q=1\r\n"),
        format!("{cdn}#fragment"),
    ] {
        assert!(!allowed_redirect(&invalid));
    }
}

#[test]
fn rejects_corruption_and_existing_destinations() {
    let dir = Temp::new("reject");
    let root = &dir.0.join("Applications");
    for (len, digest, reason) in [(1, SHA256, "size"), (3, SHA256, "SHA-256")] {
        let e = install(root, &dir.0, |archive| {
            fs::write(archive, b"bad")?;
            verify(archive, len, digest)
        })
        .unwrap_err();
        assert!(e.to_string().contains(reason));
        assert_eq!(fs::read_dir(root).unwrap().count(), 0);
    }
    let target = root.join(FOLDER);
    symlink(root.join("missing"), &target).unwrap();
    assert!(install(root, &dir.0, |_| panic!("would replace link")).is_err());
    assert!(target.is_symlink());
    fs::remove_file(&target).unwrap();
    fs::create_dir(&target).unwrap();
    fs::write(target.join("build.txt"), "ILS-old").unwrap();
    assert!(install(root, &dir.0, |_| panic!("would replace engine")).is_err());
    assert_eq!(
        fs::read_to_string(target.join("build.txt")).unwrap(),
        "ILS-old"
    );
}

#[test]
fn concurrent_callers_verify_extract_and_publish_once() {
    let dir = Temp::new("concurrent");
    let root = &dir.0;
    let apps = root.join("Applications");
    let bundle = root.join(FOLDER);
    for path in ["bin", "jbr/Contents/Home/bin", "lib", "plugins", "modules"] {
        fs::create_dir_all(bundle.join(path)).unwrap();
    }
    for file in [
        "product-info.json",
        "EULA.txt",
        "modules/module-descriptors.dat",
    ] {
        fs::write(bundle.join(file), b"fixture").unwrap();
    }
    for bin in ["bin/intellij-server", "jbr/Contents/Home/bin/java"] {
        fs::write(bundle.join(bin), b"fixture").unwrap();
        fs::set_permissions(bundle.join(bin), fs::Permissions::from_mode(0o700)).unwrap();
    }
    let fixture = |version: &str| {
        fs::write(bundle.join("build.txt"), version).unwrap();
        let zip = Command::new("/usr/bin/tar")
            .current_dir(root)
            .args(["--format=zip", "-cf", "-", "intellij-server-2027.1"])
            .output()
            .unwrap();
        assert!(zip.status.success());
        zip.stdout
    };
    let wrong = fixture("ILS-wrong");
    let error = install(&apps, root, |archive| {
        fs::write(archive, &wrong)?;
        verify(archive, wrong.len() as u64, &crate::standalone::sha(&wrong))
    })
    .unwrap_err();
    assert!(error.to_string().contains("incompatible"), "{error}");
    assert!(!apps.join(FOLDER).exists());

    let zip = fixture(ENGINE);
    let count = AtomicUsize::new(0);
    let run = || {
        let target = install(&apps, root, |archive| {
            count.fetch_add(1, Ordering::Relaxed);
            fs::write(archive, &zip)?;
            verify(archive, zip.len() as u64, &crate::standalone::sha(&zip))
        })
        .unwrap();
        assert_eq!(target, apps.join(FOLDER));
        check(&target).unwrap();
    };
    std::thread::scope(|scope| {
        for _ in 0..4 {
            scope.spawn(run);
        }
    });
    assert_eq!(count.load(Ordering::Relaxed), 1);
    assert_eq!(fs::read_dir(&apps).unwrap().count(), 1);
    let i = Installation {
        home: root.clone(),
        state: root.join(".ijctl"),
        project: root.join("checkout"),
    };
    let native = apps.join(FOLDER);
    let legacy = i.state.join("engines").join(ENGINE);
    assert_eq!(
        existing(&i, vec![native.clone()]).unwrap(),
        Some(native.clone())
    );
    assert!(!i.state.exists());
    fs::DirBuilder::new()
        .recursive(true)
        .mode(0o700)
        .create(legacy.parent().unwrap())
        .unwrap();
    let vendor = root
        .join("Library/Application Support/JetBrains/IntelliJServer")
        .join(FOLDER);
    fs::create_dir_all(vendor.parent().unwrap()).unwrap();
    fs::rename(&bundle, &vendor).unwrap();
    assert_eq!(
        existing(&i, jetbrains_locations(root)).unwrap(),
        Some(vendor.clone())
    );
    let cached = root
        .join("Library/Caches/JetBrains/IntelliJServer")
        .join(ENGINE)
        .join("intellij-server");
    fs::create_dir_all(cached.parent().unwrap()).unwrap();
    fs::rename(vendor, &cached).unwrap();
    assert_eq!(
        existing(&i, jetbrains_locations(root)).unwrap(),
        Some(cached.clone())
    );
    fs::rename(cached, &legacy).unwrap();
    assert_eq!(
        existing(&i, jetbrains_locations(root)).unwrap(),
        Some(legacy.clone())
    );
    assert_eq!(existing(&i, vec![native.clone()]).unwrap(), Some(native));
    assert_eq!(existing(&i, vec![]).unwrap(), Some(legacy.clone()));
    check(&legacy).unwrap();
}
