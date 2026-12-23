RUN: double-click start.bat. Keep the black window open.

CONNECT YOUTUBE
1. console.cloud.google.com: create a project and enable "YouTube Data API v3".
2. Set up the OAuth consent screen (External) and add your Gmail as a test user.
3. Credentials > Create credentials > OAuth client ID > Desktop app. Download the JSON,
   rename it client_secret.json and put it in this folder.
4. Click "Upload to YouTube" on a clip and sign in. Uploads arrive as private.

CONNECT INSTAGRAM
1. Make your account Creator or Business and link it to a Facebook Page.
2. developers.facebook.com: create an app and set up Instagram with Facebook Login.
3. Get a user access token with instagram_basic, instagram_content_publish and
   pages_show_list, plus your Instagram user ID.
4. Create instagram.json in this folder:
   {"user_id": "YOUR_ID", "access_token": "YOUR_TOKEN"}
Tokens expire, so replace it when posting stops working.

PRIVATE FILES: key.txt, client_secret.json, youtube_token.json, instagram.json. Never share them.
