using Mesen.Config;
using Mesen.Config.Shortcuts;
using Mesen.Interop;
using Mesen.Mcp;
using System;
using System.Collections.Generic;
using System.IO;
using System.Security.Cryptography;

namespace Mesen.Tas
{
	public class TasPlayerException : Exception
	{
		public TasPlayerException(string message) : base(message) { }
	}

	/// <summary>Snapshot of the playback, polled by the TAS player window.</summary>
	public struct TasPlayerStatus
	{
		public bool Playing;
		public bool Finished;
		public int Frame;
		public int TotalFrames;
		public uint LagFrames;
		public bool Paused;
		/// <summary>Buttons of the movie row the controllers hold now (BizHawk order UDLRsSYBXAlr, '.' = released), per used port.</summary>
		public string Input;
	}

	/// <summary>
	/// Plays a BizHawk .bk2 (or a Mesen .bk2 written by the MCP server) in the running emulator: the movie rows are loaded into the
	/// core's TAS input provider, the console is power cycled with the movie's sync settings, and from then on the provider feeds the
	/// pads. The provider restarts the movie by itself at every power cycle/reset while a playback is active (auto start).
	/// </summary>
	public sealed class TasPlayer : IDisposable
	{
		private static readonly Lazy<TasPlayer> LazyInstance = new Lazy<TasPlayer>(() => new TasPlayer());
		public static TasPlayer Instance => LazyInstance.Value;

		private TasMovie? _movie;
		private byte[]? _startState;
		private string? _startStatePath;
		private NotificationListener? _listener;
		private bool _playing;
		private bool _finished;
		private int _lagCountedThrough;
		private uint _lagCount;

		public event Action? Changed;

		public bool IsLoaded => _movie != null;
		public bool IsPlaying => _playing;
		public string? Path { get; private set; }
		public int FrameOffset { get; private set; }
		public int FrameCount => _movie?.Count ?? 0;
		public string Name => _movie?.Name ?? "";
		public string Author => _movie?.Author ?? "";
		public string GameName => _movie != null && _movie.RomName.Length > 0 ? _movie.RomName : "";
		public int RerecordCount => _movie?.RerecordCount ?? 0;
		public string RomSha1 => _movie?.RomSha1 ?? "";
		public IReadOnlyList<string> Warnings => (IReadOnlyList<string>?)_movie?.Warnings ?? Array.Empty<string>();

		/// <summary>The movie runs this long at the SNES frame rate.</summary>
		public TimeSpan Duration => TimeSpan.FromSeconds(FrameCount / 60.0988);

		private TasPlayer()
		{
		}

		/// <summary>Reads a movie file. Nothing is changed in the emulator until <see cref="Start"/>.</summary>
		public void Load(string path, int frameOffset)
		{
			Stop();

			McpBk2.Imported imported;
			string ext = System.IO.Path.GetExtension(path).ToLowerInvariant();
			bool native = ext == ".msm" || ext == "." + Utilities.FileDialogHelper.MesenMovieExt;
			try {
				//.bk2: BizHawk movies and the ones exported by the MCP server (tas_export_bk2); .mmo/.msm: native Mesen movies
				imported = native ? McpBk2.ReadMsm(path) : McpBk2.Read(path);
			} catch(Exception ex) {
				throw new TasPlayerException($"The file could not be read as a {(native ? "Mesen" : ".bk2")} movie: {ex.Message}");
			}

			TasMovie movie = imported.Movie;
			if(movie.Count == 0) {
				throw new TasPlayerException("The movie contains no input.");
			}

			if(frameOffset > 0) {
				movie.InsertRows(0, frameOffset);
				movie.Warnings.Add($"The input was shifted by {frameOffset} frames (empty frames inserted at the start).");
			} else if(frameOffset < 0) {
				movie.DeleteRows(0, -frameOffset);
				movie.Warnings.Add($"The input was shifted by {frameOffset} frames (first frames dropped).");
			}
			if(imported.ResetEvents > 0) {
				movie.Warnings.Add($"The movie has {imported.ResetEvents} Reset/Power event(s) that are not replayed.");
			}

			_movie = movie;
			_startState = imported.StartState;
			Path = path;
			FrameOffset = frameOffset;
			_finished = false;
			Changed?.Invoke();
		}

		/// <summary>Null when the loaded game is the ROM the movie was made for (or the ROM cannot be hashed), else a description.</summary>
		public string? CheckRom()
		{
			if(_movie == null) {
				return "No movie loaded.";
			}
			if(!EmuApi.IsRunning()) {
				return "Load the game first (File > Open).";
			}
			RomInfo info = EmuApi.GetRomInfo();
			if(info.ConsoleType != ConsoleType.Snes) {
				return "TAS playback supports SNES games only.";
			}
			if(_movie.RomSha1.Length == 0 || string.IsNullOrWhiteSpace(info.RomPath) || !File.Exists(info.RomPath)) {
				return null;
			}

			byte[] data = File.ReadAllBytes(info.RomPath);
			if(string.Equals(Sha1(data, 0), _movie.RomSha1, StringComparison.OrdinalIgnoreCase)) {
				return null;
			}
			//Copier header: BizHawk hashes the ROM without it
			if(data.Length % 1024 == 512 && string.Equals(Sha1(data, 512), _movie.RomSha1, StringComparison.OrdinalIgnoreCase)) {
				return null;
			}
			return $"The movie was made for a ROM with SHA-1 {_movie.RomSha1.ToUpperInvariant()}; the loaded ROM differs.";
		}

		private static string Sha1(byte[] data, int skip)
		{
			return Convert.ToHexString(SHA1.HashData(new ReadOnlySpan<byte>(data, skip, data.Length - skip)));
		}

		/// <summary>
		/// Mesen unpacks MesenCore.dll into its home folder at startup and silently keeps the old file when it is in use (for example by an
		/// MCP server or a second Mesen). The TAS exports are missing from such an outdated library.
		/// </summary>
		private static void RequireNativeSupport()
		{
			try {
				InputApi.TasSetAutoStart(false);
			} catch(Exception ex) when(ex is EntryPointNotFoundException || ex is DllNotFoundException) {
				throw new TasPlayerException(
					"The native library loaded by Mesen (MesenCore.dll in " + ConfigManager.HomeFolder + ") is outdated and has no TAS support. " +
					"Close every other Mesen and MesenMcpHost process (the MCP server of your editor keeps the file locked), then restart Mesen so it can replace the file."
				);
			}
		}

		/// <summary>Starts the movie from its beginning: applies its sync settings, then power cycles (or loads the start state).</summary>
		public unsafe void Start(bool ignoreRomMismatch)
		{
			TasMovie movie = _movie ?? throw new TasPlayerException("Load a movie first.");
			if(!EmuApi.IsRunning()) {
				throw new TasPlayerException("Load the game first (File > Open).");
			}
			RequireNativeSupport();
			string? romProblem = CheckRom();
			if(romProblem != null && !(ignoreRomMismatch && EmuApi.IsRunning() && EmuApi.GetRomInfo().ConsoleType == ConsoleType.Snes)) {
				throw new TasPlayerException(romProblem);
			}

			string? statePath = null;
			if(_startState != null) {
				statePath = System.IO.Path.Combine(ConfigManager.HomeFolder, "tas_start.mss");
				File.WriteAllBytes(statePath, _startState);
				_startStatePath = statePath;
			}

			//The sync settings go to the core, but the user's configuration object keeps its own values: the movie must not leak into settings.json
			TasSyncSettings original = TasSyncSettings.Capture();
			movie.Sync.Apply();
			original.SetConfigFields();

			InputApi.TasTruncate(0);
			ushort[] rows = movie.Slice(0, movie.Count);
			fixed(ushort* p = rows) {
				InputApi.TasSetRows(0, (uint)movie.Count, p);
			}
			InputApi.TasSetEnabled(true);
			InputApi.TasSetAutoStart(true);

			_listener?.Dispose();
			_listener = new NotificationListener();
			_listener.OnNotification += OnNotification;

			_playing = true;
			_finished = false;
			_lagCountedThrough = 0;
			_lagCount = 0;

			if(statePath != null) {
				EmuApi.LoadStateFile(statePath);
				InputApi.TasSetPosition(0);
			} else {
				EmuApi.ExecuteShortcut(new ExecuteShortcutParams() { Shortcut = EmulatorShortcut.ExecPowerCycle });
			}
			EmuApi.Resume();
			Changed?.Invoke();
		}

		/// <summary>Ends the playback and gives the controllers back to the user. The game keeps running from where it is.</summary>
		public void Stop()
		{
			if(!_playing) {
				return;
			}
			_playing = false;
			_listener?.Dispose();
			_listener = null;
			try {
				InputApi.TasSetAutoStart(false);
				InputApi.TasSetEnabled(false);
				InputApi.TasTruncate(0);
			} catch {
			}
			if(_startStatePath != null) {
				try { File.Delete(_startStatePath); } catch { }
				_startStatePath = null;
			}
			Changed?.Invoke();
		}

		private void OnNotification(NotificationEventArgs e)
		{
			switch(e.NotificationType) {
				case ConsoleNotificationType.EmulationStopped:
				case ConsoleNotificationType.BeforeGameUnload:
					Stop();
					break;

				case ConsoleNotificationType.GameLoaded:
					//Another game was loaded: the movie does not apply to it. Our own power cycle is reported as a power cycle load.
					if(e.Parameter == IntPtr.Zero || !System.Runtime.InteropServices.Marshal.PtrToStructure<GameLoadedEventParams>(e.Parameter).IsPowerCycle) {
						Stop();
					}
					break;
			}
		}

		public TasPlayerStatus GetStatus()
		{
			TasPlayerStatus status = new TasPlayerStatus() { Playing = _playing, TotalFrames = FrameCount };
			if(!_playing) {
				status.Finished = _finished;
				return status;
			}

			TasProviderState state = new TasProviderState();
			InputApi.TasGetState(ref state);
			status.Frame = Math.Max(0, Math.Min(state.Frame, FrameCount));
			status.LagFrames = CountLagFrames(status.Frame);
			status.Paused = EmuApi.IsPaused();
			status.Input = FormatInput(status.Frame - 1);
			if(state.EndReached || state.Frame >= FrameCount) {
				status.Finished = true;
			}
			return status;
		}

		/// <summary>
		/// Lag frames of the movie so far (rows whose input the game never read). A row's lag flag is final once the next row was
		/// applied, so rows [0, frame - 1) are counted, incrementally (the per-poll lag log of the core).
		/// </summary>
		private unsafe uint CountLagFrames(int frame)
		{
			int final = Math.Max(0, frame - 1);
			if(final < _lagCountedThrough) {
				//Moved backwards (state load): count again from the start
				_lagCountedThrough = 0;
				_lagCount = 0;
			}
			const int chunk = 65536;
			byte[] buffer = new byte[Math.Min(chunk, Math.Max(1, final - _lagCountedThrough))];
			while(_lagCountedThrough < final) {
				int count = Math.Min(buffer.Length, final - _lagCountedThrough);
				fixed(byte* p = buffer) {
					InputApi.TasGetLagLog((uint)_lagCountedThrough, (uint)count, p);
				}
				for(int i = 0; i < count; i++) {
					if(buffer[i] == 2) {
						_lagCount++;
					}
				}
				_lagCountedThrough += count;
			}
			return _lagCount;
		}

		//Mask bit order: a b x y l r up down left right select start; shown in BizHawk's order UDLRsSYBXAlr
		private static readonly int[] DisplayBits = { 6, 7, 8, 9, 10, 11, 3, 1, 2, 0, 4, 5 };
		private const string DisplayChars = "UDLRsSYBXAlr";

		public static string FormatMask(ushort mask)
		{
			char[] chars = new char[DisplayBits.Length];
			for(int i = 0; i < DisplayBits.Length; i++) {
				chars[i] = (mask & (1 << DisplayBits[i])) != 0 ? DisplayChars[i] : '.';
			}
			return new string(chars);
		}

		private string FormatInput(int row)
		{
			TasMovie? movie = _movie;
			if(movie == null || row < 0 || row >= movie.Count) {
				return "";
			}
			List<string> ports = new List<string>();
			for(int port = 0; port < 2; port++) {
				ushort mask = movie.Get(row, port);
				if(port == 0 || mask != 0) {
					ports.Add($"P{port + 1} {FormatMask(mask)}");
				}
			}
			return string.Join("   ", ports);
		}

		/// <summary>Pauses or resumes emulation (the movie keeps its position).</summary>
		public void TogglePause()
		{
			if(!EmuApi.IsRunning()) {
				return;
			}
			if(EmuApi.IsPaused()) {
				EmuApi.Resume();
			} else {
				EmuApi.Pause();
			}
			Changed?.Invoke();
		}

		/// <summary>Pauses and runs exactly one frame (the next movie row).</summary>
		public void FrameStep()
		{
			if(!EmuApi.IsRunning()) {
				return;
			}
			if(!EmuApi.IsPaused()) {
				EmuApi.Pause();
			}
			EmuApi.ExecuteShortcut(new ExecuteShortcutParams() { Shortcut = EmulatorShortcut.RunSingleFrame });
			Changed?.Invoke();
		}

		/// <summary>Called by the window timer: stops the playback when the movie has run out of input.</summary>
		public TasPlayerStatus Poll()
		{
			TasPlayerStatus status = GetStatus();
			if(status.Playing && status.Finished) {
				_finished = true;
				Stop();
				status.Playing = false;
			}
			return status;
		}

		public void Dispose()
		{
			Stop();
		}
	}
}
