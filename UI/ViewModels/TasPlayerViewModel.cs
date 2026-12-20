using Mesen.Interop;
using Mesen.Tas;
using CommunityToolkit.Mvvm.ComponentModel;
using System;
using System.Linq;

namespace Mesen.ViewModels
{
	public partial class TasPlayerViewModel : ViewModelBase
	{
		[ObservableProperty] public partial string MoviePath { get; set; } = "";
		[ObservableProperty] public partial string GameName { get; set; } = "";
		[ObservableProperty] public partial string Author { get; set; } = "";
		[ObservableProperty] public partial string Length { get; set; } = "";
		[ObservableProperty] public partial string Rerecords { get; set; } = "";
		[ObservableProperty] public partial string RomStatus { get; set; } = "";
		[ObservableProperty] public partial bool RomStatusIsError { get; set; }
		[ObservableProperty] public partial string WarningsText { get; set; } = "";
		[ObservableProperty] public partial string StatusText { get; set; } = "";
		[ObservableProperty] public partial double Progress { get; set; }
		[ObservableProperty] public partial bool CanStart { get; set; }
		[ObservableProperty] public partial bool CanStop { get; set; }
		[ObservableProperty] public partial bool CanLoad { get; set; } = true;
		[ObservableProperty] public partial bool ShowMovieInfo { get; set; }
		[ObservableProperty] public partial int FrameOffset { get; set; }
		[ObservableProperty] public partial bool IgnoreRomMismatch { get; set; }
		[ObservableProperty] public partial string FrameText { get; set; } = "-";
		[ObservableProperty] public partial string LagText { get; set; } = "-";
		[ObservableProperty] public partial string InputText { get; set; } = "-";
		[ObservableProperty] public partial bool CanPause { get; set; }
		[ObservableProperty] public partial string PauseText { get; set; } = "Pause";

		private bool _wasPlaying;
		private int _lastFrame;

		public TasPlayerViewModel()
		{
			Update();
		}

		public void LoadMovie(string path)
		{
			TasPlayer player = TasPlayer.Instance;
			try {
				player.Load(path, FrameOffset);
				StatusText = "";
			} catch(TasPlayerException ex) {
				StatusText = ex.Message;
			}
			Update();
		}

		/// <summary>Re-reads the movie with the current frame offset (the offset only applies when a file is loaded).</summary>
		public void ReloadMovie()
		{
			if(TasPlayer.Instance.Path != null && !TasPlayer.Instance.IsPlaying) {
				LoadMovie(TasPlayer.Instance.Path);
			}
		}

		public void Start()
		{
			try {
				TasPlayer.Instance.Start(IgnoreRomMismatch);
				StatusText = "";
			} catch(TasPlayerException ex) {
				StatusText = ex.Message;
			} catch(Exception ex) {
				TasPlayer.Instance.Stop();
				StatusText = "Playback failed: " + ex.Message;
			}
			Update();
		}

		public void TogglePause()
		{
			TasPlayer.Instance.TogglePause();
			Update();
		}

		public void FrameStep()
		{
			TasPlayer.Instance.FrameStep();
			Update();
		}

		public void Stop()
		{
			TasPlayer.Instance.Stop();
			Update();
		}

		/// <summary>Refreshes everything from the player; called by the window timer.</summary>
		public void Update()
		{
			TasPlayer player = TasPlayer.Instance;
			TasPlayerStatus status = player.Poll();

			MoviePath = player.Path ?? "";
			ShowMovieInfo = player.IsLoaded;
			CanLoad = !status.Playing;
			CanStop = status.Playing;
			CanPause = status.Playing;
			PauseText = status.Playing && status.Paused ? "Resume" : "Pause";

			if(player.IsLoaded) {
				GameName = player.GameName;
				Author = player.Author;
				TimeSpan duration = player.Duration;
				Length = $"{player.FrameCount:N0} frames ({(int)duration.TotalHours}:{duration.Minutes:D2}:{duration.Seconds:D2})";
				Rerecords = player.RerecordCount.ToString("N0");
				WarningsText = string.Join(Environment.NewLine, player.Warnings);

				string? romProblem = player.CheckRom();
				RomStatusIsError = romProblem != null;
				RomStatus = romProblem ?? "OK: the loaded ROM matches the movie.";
				CanStart = !status.Playing && (romProblem == null || (IgnoreRomMismatch && EmuApi.IsRunning()));
			} else {
				CanStart = false;
				RomStatus = "";
				RomStatusIsError = false;
				WarningsText = "";
			}

			if(status.Playing) {
				_wasPlaying = true;
				_lastFrame = status.Frame;
				Progress = status.TotalFrames > 0 ? 100.0 * status.Frame / status.TotalFrames : 0;
				FrameText = $"{status.Frame:N0} / {status.TotalFrames:N0}";
				LagText = status.LagFrames.ToString("N0");
				InputText = string.IsNullOrEmpty(status.Input) ? "-" : status.Input;
				StatusText = status.Paused ? "Paused." : "Playing.";
			} else if(_wasPlaying) {
				//The playback ended since the last update (Stop, the end of the movie, or the game was closed)
				_wasPlaying = false;
				if(status.Finished) {
					Progress = 100;
					StatusText = $"The movie finished after {status.TotalFrames:N0} frames. The controllers are yours again.";
				} else {
					StatusText = $"Stopped at frame {_lastFrame:N0}. The controllers are yours again.";
				}
			}
		}
	}
}
