/* config.js -- the only settings you should need to edit. */
const CONFIG = {
  // Every map's .schem goes here (you own the world, so it always comes to you).
  // If you change it, change EMAIL_TO in the Google Apps Script too -- the
  // script is what actually sends the email.
  EMAIL_TO: "noahfullertown@gmail.com",

  // The Google Apps Script web app URL (ends in /exec). Leave "" until it's
  // set up: maps will then use the share sheet instead of sending
  // automatically, and new backgrounds won't upload.
  SCRIPT_URL: "",

  // Where backgrounds/frames live. Blank = worked out from the site address
  // (yourname.github.io -> repo "yourname/yourname.github.io").
  GITHUB_REPO: "",
  GITHUB_BRANCH: "main",
  APP_FOLDER: "mapart",   // the app's folder inside the repo
};

CONFIG.GITHUB_REPO = CONFIG.GITHUB_REPO || (() => {
  const user = self.location.hostname.replace(/\.github\.io$/, "");
  return `${user}/${user}.github.io`;
})();
