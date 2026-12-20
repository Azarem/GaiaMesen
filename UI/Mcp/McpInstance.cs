using Mesen.Config;
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.IO.Compression;
using System.Text.Json.Nodes;

namespace Mesen.Mcp
{
	/// <summary>
	/// Per-host isolation for the MCP server.
	///
	/// Every MCP host runs in its own instance folder, which becomes Mesen's home folder for that process:
	/// settings snapshot, battery saves, save states, debugger files (CDL), Lua script data, recent games,
	/// temp files, named-slot states and (by default) the results folder all live there. Several hosts (one per agent) can therefore run on the same machine at the
	/// same time without sharing files, and none of them writes to or locks the user's own Mesen home
	/// folder, so a desktop Mesen keeps running undisturbed.
	///
	/// The user's home folder is only ever read: settings.json is copied into the instance as a read-only
	/// snapshot (the host never saves settings), and the Firmware and Saves files are copied in so that
	/// BIOS-dependent games and existing battery saves keep working. Numbered save-state slots of the
	/// desktop UI (--mcp-savestateslot) are read from the instance first, then from the user's home.
	///
	/// The folder is chosen automatically (a new folder under &lt;temp&gt;/GaiaMesen-mcp per process) or
	/// set with --mcp-instance-dir=&lt;dir&gt;. An instance folder is locked while a host uses it, so two
	/// hosts can never share one; the second host exits with an error. An automatic folder is deleted when
	/// its host exits, unless results were written to its default results folder (then it is pruned after
	/// a few days). Native libraries are not copied per instance: they load from next to the host or from a
	/// shared read-only cache.
	/// </summary>
	internal static class McpInstance
	{
		public const string AutoRootFolderName = "GaiaMesen-mcp";
		private const string LockFileName = ".instance.lock";
		private const string InfoFileName = "instance.json";
		private static readonly TimeSpan StaleAge = TimeSpan.FromDays(3);
		private const long MaxSeedFileSize = 32 * 1024 * 1024;

		private static readonly TimeSpan NativeCacheStaleAge = TimeSpan.FromDays(14);
		private static readonly Dictionary<string, string> _nativeLibraries = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);

		private static FileStream? _lock;

		/// <summary>The instance folder (this host's Mesen home folder).</summary>
		public static string Dir { get; private set; } = "";

		/// <summary>The user's own Mesen home folder (read only).</summary>
		public static string UserHome { get; private set; } = "";

		/// <summary>True when the folder was created automatically (no --mcp-instance-dir).</summary>
		public static bool IsAutomatic { get; private set; }

		public static bool IsInitialized => _lock != null;

		/// <summary>Scratch folder for temporary files (states used internally by tools, etc.).</summary>
		public static string TempDir
		{
			get
			{
				string dir = IsInitialized ? Path.Combine(Dir, "temp") : Path.GetTempPath();
				Directory.CreateDirectory(dir);
				return dir;
			}
		}

		/// <summary>Folder for the state files of named slots (load_rom slot / switch_slot).</summary>
		public static string SlotDir
		{
			get
			{
				string dir = Path.Combine(Dir, "slots");
				Directory.CreateDirectory(dir);
				return dir;
			}
		}

		/// <summary>Default results folder when --mcp-results-dir is not given.</summary>
		public static string DefaultResultsDir => Path.Combine(Dir, "results");

		public static string AutoRoot => Path.Combine(Path.GetTempPath(), AutoRootFolderName);

		/// <summary>Shared read-only cache of the native libraries unpacked from Dependencies.zip.</summary>
		public static string NativeCacheRoot => Path.Combine(AutoRoot, ".native");

		/// <summary>
		/// Picks and locks the instance folder and makes it Mesen's home folder. Must run before anything
		/// reads ConfigManager.HomeFolder or loads the native core.
		/// </summary>
		public static void Init(string? requestedDir)
		{
			UserHome = ConfigManager.ResolveDefaultHomeFolder();

			if(!string.IsNullOrWhiteSpace(requestedDir)) {
				Dir = Path.GetFullPath(requestedDir);
				IsAutomatic = false;
			} else {
				PruneStaleAutoInstances();
				string name = $"{DateTime.Now:yyyyMMdd-HHmmss}-{Environment.ProcessId}-{Guid.NewGuid().ToString("N").Substring(0, 8)}";
				Dir = Path.Combine(AutoRoot, name);
				IsAutomatic = true;
			}

			if(PathsEqual(Dir, UserHome)) {
				throw new McpInstanceException($"The MCP instance folder cannot be the Mesen home folder ({UserHome}).");
			}

			Directory.CreateDirectory(Dir);
			try {
				_lock = new FileStream(Path.Combine(Dir, LockFileName), FileMode.OpenOrCreate, FileAccess.ReadWrite, FileShare.None);
			} catch(IOException ex) {
				throw new McpInstanceException($"The MCP instance folder '{Dir}' is already used by another MCP host. Give each host its own --mcp-instance-dir (or omit it to get a unique folder).", ex);
			}

			WriteInfo();
			SeedFromUserHome();
			ConfigManager.SetHomeFolderOverride(Dir);
			McpDebugLog.Info($"MCP instance folder: '{Dir}' (automatic={IsAutomatic}); user home (read only): '{UserHome}'.");
		}

		/// <summary>
		/// Unpacks the embedded Dependencies.zip. Data files (NES game database, Satellaview files) go into the
		/// instance folder; native libraries (MesenCore in single-file builds, SkiaSharp, HarfBuzz) go into a shared,
		/// content-addressed cache (&lt;temp&gt;/GaiaMesen-mcp/.native/&lt;size-crc&gt;/), written once and only ever read
		/// afterwards, so concurrent hosts never overwrite a library another host has loaded.
		/// </summary>
		public static void ExtractDependencies()
		{
			using Stream? depStream = typeof(ConfigManager).Assembly.GetManifestResourceStream("Mesen.Dependencies.zip");
			if(depStream == null) {
				return;
			}

			using ZipArchive zip = new(depStream);
			foreach(ZipArchiveEntry entry in zip.Entries) {
				if(entry.FullName.StartsWith("Internal") || string.IsNullOrEmpty(entry.Name)) {
					continue;
				}
				try {
					if(IsNativeLibrary(entry.Name)) {
						string folder = Path.Combine(NativeCacheRoot, $"{entry.Length:x}-{entry.Crc32:x8}");
						string target = Path.Combine(folder, entry.Name);
						if(!File.Exists(target)) {
							Directory.CreateDirectory(folder);
							string tmp = target + "." + Guid.NewGuid().ToString("N") + ".tmp";
							entry.ExtractToFile(tmp, true);
							try {
								File.Move(tmp, target);
							} catch(IOException) {
								//Another host extracted the same file at the same time
								File.Delete(tmp);
							}
						}
						TouchCacheFolder(folder);
						_nativeLibraries[entry.Name] = target;
					} else {
						string target = Path.Combine(Dir, entry.FullName);
						if(!File.Exists(target)) {
							Directory.CreateDirectory(Path.GetDirectoryName(target)!);
							entry.ExtractToFile(target, false);
						}
					}
				} catch(Exception ex) {
					McpDebugLog.Error($"Could not extract '{entry.FullName}'.", ex);
				}
			}
			PruneNativeCache();
		}

		/// <summary>Where to load a native library from: next to the host, the native cache, then the instance folder.</summary>
		public static string? ResolveNativeLibrary(string fileName)
		{
			string local = Path.Combine(AppContext.BaseDirectory, fileName);
			if(File.Exists(local)) {
				return local;
			}
			if(_nativeLibraries.TryGetValue(fileName, out string? cached) && File.Exists(cached)) {
				return cached;
			}
			if(!string.IsNullOrEmpty(Dir)) {
				string inInstance = Path.Combine(Dir, fileName);
				if(File.Exists(inInstance)) {
					return inInstance;
				}
			}
			return null;
		}

		/// <summary>
		/// The settings are a snapshot of the user's settings: make sure nothing in them points the core
		/// back at shared folders (folder overrides would send saves/states/screenshots to the user's folders).
		/// </summary>
		public static void IsolateConfig(Configuration config)
		{
			PreferencesConfig p = config.Preferences;
			p.OverrideAviFolder = false;
			p.OverrideMovieFolder = false;
			p.OverrideSaveDataFolder = false;
			p.OverrideSaveStateFolder = false;
			p.OverrideScreenshotFolder = false;
			p.OverrideWaveFolder = false;
		}

		/// <summary>Finds a numbered save-state slot file: this instance first, then the user's own home folder (read only).</summary>
		public static string ResolveStateSlot(string romPath, int slot)
		{
			string fileName = $"{Path.GetFileNameWithoutExtension(romPath)}_{slot}.mss";
			string local = Path.Combine(Dir, "SaveStates", fileName);
			if(File.Exists(local) || string.IsNullOrEmpty(UserHome)) {
				return local;
			}
			string user = Path.Combine(UserHome, "SaveStates", fileName);
			return File.Exists(user) ? user : local;
		}

		public static JsonObject Describe()
		{
			return new JsonObject() {
				["dir"] = Dir,
				["automatic"] = IsAutomatic,
				["userHomeFolder"] = UserHome,
				["processId"] = Environment.ProcessId
			};
		}

		/// <summary>
		/// Releases the lock and removes the scratch folder. An automatic instance folder is deleted entirely
		/// unless its default results folder was used (then it is kept and pruned after a few days); an explicit
		/// --mcp-instance-dir is always kept.
		/// </summary>
		public static void Shutdown(string? resultsDirInUse)
		{
			if(string.IsNullOrEmpty(Dir)) {
				return;
			}

			try {
				string temp = Path.Combine(Dir, "temp");
				if(Directory.Exists(temp)) {
					Directory.Delete(temp, true);
				}
			} catch { }

			try {
				_lock?.Dispose();
			} catch { }
			_lock = null;

			if(IsAutomatic) {
				try {
					string results = DefaultResultsDir;
					bool resultsKept = resultsDirInUse != null && PathsEqual(resultsDirInUse, results) && Directory.Exists(results) && Directory.EnumerateFileSystemEntries(results).GetEnumerator().MoveNext();
					if(!resultsKept) {
						Directory.Delete(Dir, true);
					}
				} catch { }
			}
		}

		private static void WriteInfo()
		{
			try {
				JsonObject info = new JsonObject() {
					["processId"] = Environment.ProcessId,
					["startedUtc"] = DateTime.UtcNow.ToString("O"),
					["automatic"] = IsAutomatic,
					["userHomeFolder"] = UserHome,
					["host"] = Environment.ProcessPath
				};
				File.WriteAllText(Path.Combine(Dir, InfoFileName), info.ToJsonString(new System.Text.Json.JsonSerializerOptions() { WriteIndented = true }));
			} catch(Exception ex) {
				McpDebugLog.Error("Could not write instance.json.", ex);
			}
		}

		private static void SeedFromUserHome()
		{
			if(string.IsNullOrEmpty(UserHome) || !Directory.Exists(UserHome)) {
				return;
			}

			//Settings: a read-only snapshot (the host never saves settings). Kept if the instance folder already has its own.
			CopyIfMissing(Path.Combine(UserHome, "settings.json"), Path.Combine(Dir, "settings.json"));

			//Firmware (BIOS/coprocessor dumps) and battery saves, so games behave as in the desktop UI.
			foreach(string folder in new[] { "Firmware", "Saves" }) {
				string src = Path.Combine(UserHome, folder);
				if(!Directory.Exists(src)) {
					continue;
				}
				try {
					foreach(string file in Directory.EnumerateFiles(src, "*", SearchOption.AllDirectories)) {
						string rel = Path.GetRelativePath(src, file);
						CopyIfMissing(file, Path.Combine(Dir, folder, rel));
					}
				} catch(Exception ex) {
					McpDebugLog.Error($"Could not seed '{folder}' from the user's home folder.", ex);
				}
			}
		}

		private static void CopyIfMissing(string src, string dst)
		{
			try {
				if(File.Exists(dst) || !File.Exists(src) || new FileInfo(src).Length > MaxSeedFileSize) {
					return;
				}
				Directory.CreateDirectory(Path.GetDirectoryName(dst)!);
				//Read with FileShare.ReadWrite so a running desktop Mesen writing the file is never blocked.
				using(FileStream input = new FileStream(src, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete))
				using(FileStream output = new FileStream(dst, FileMode.CreateNew, FileAccess.Write, FileShare.None)) {
					input.CopyTo(output);
				}
			} catch(Exception ex) {
				McpDebugLog.Error($"Could not copy '{src}' into the instance folder.", ex);
			}
		}

		private static void PruneStaleAutoInstances()
		{
			try {
				if(!Directory.Exists(AutoRoot)) {
					return;
				}
				foreach(string dir in Directory.EnumerateDirectories(AutoRoot)) {
					try {
						if(Path.GetFileName(dir).StartsWith(".")) {
							continue;
						}
						if(DateTime.UtcNow - Directory.GetLastWriteTimeUtc(dir) < StaleAge) {
							continue;
						}
						string lockPath = Path.Combine(dir, LockFileName);
						if(File.Exists(lockPath)) {
							//Still in use by a running host: opening it exclusively fails.
							using(new FileStream(lockPath, FileMode.Open, FileAccess.ReadWrite, FileShare.None)) { }
						}
						Directory.Delete(dir, true);
					} catch {
						//In use or partially locked: try again next time.
					}
				}
			} catch { }
		}

		private static bool IsNativeLibrary(string name)
		{
			string ext = Path.GetExtension(name).ToLowerInvariant();
			return ext == ".dll" || ext == ".so" || ext == ".dylib";
		}

		private static void TouchCacheFolder(string folder)
		{
			try {
				File.WriteAllText(Path.Combine(folder, ".used"), DateTime.UtcNow.ToString("O"));
			} catch { }
		}

		private static void PruneNativeCache()
		{
			try {
				foreach(string dir in Directory.EnumerateDirectories(NativeCacheRoot)) {
					try {
						string marker = Path.Combine(dir, ".used");
						DateTime used = File.Exists(marker) ? File.GetLastWriteTimeUtc(marker) : Directory.GetLastWriteTimeUtc(dir);
						if(DateTime.UtcNow - used > NativeCacheStaleAge) {
							//Fails (and is retried later) while a running host has the library loaded
							Directory.Delete(dir, true);
						}
					} catch { }
				}
			} catch { }
		}

		private static bool PathsEqual(string a, string b)
		{
			if(string.IsNullOrEmpty(a) || string.IsNullOrEmpty(b)) {
				return false;
			}
			StringComparison cmp = OperatingSystem.IsWindows() || OperatingSystem.IsMacOS() ? StringComparison.OrdinalIgnoreCase : StringComparison.Ordinal;
			return string.Equals(Path.TrimEndingDirectorySeparator(Path.GetFullPath(a)), Path.TrimEndingDirectorySeparator(Path.GetFullPath(b)), cmp);
		}
	}

	internal sealed class McpInstanceException : Exception
	{
		public McpInstanceException(string message, Exception? inner = null) : base(message, inner)
		{
		}
	}
}
