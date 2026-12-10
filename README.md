# SnowMap Project
This project was created as a personal project and for my CS 452 class. However for that class we were just told to make something so this is primarily a personal project. I decided to do this after I learned about how data pipelines work and thought this would be a cool application of these skills. This also was a great opportunity to learn how to build with AI. I used Chat-GPT's codex for this project with a little help in initial planning from Claude.

## Purpose of the Project

The goal with this project is to make data about Utah's snow more accessible and to hopefully bring more attention and awareness to the drought conditions in Utah and throughout the Western United States. This has been a problem for about 25 years and only looks to be getting worse. Our reservoirs levels are dropping and the weather patterns are becoming more inconsistent. While just one person there are limits to what I can do to help conserve and manage water I can help spread awareness. 

The current tools out there for seeing snow levels that I was able to find were not quite what I wanted. I had found county wide maps however while useful I felt these were too generalized. I know from personal experience that snow and weather conditions can vary from one side of Utah county to another.  

## What I learned
### How to deal with larger datasets
   
  This is the largest amount of data I have worked with. It came out to a couple of GB a year. I was hoping to have a larger historical backlog but due to the free tier constraints for Big Query and wanting to save some of that for future incoming data I only backfilled a year. Also with this I worked to design a schema that would help reduce the amount of stored data. See more on that below.  
  
### The importance of having good AI prompts
  This is necessary whenever you are coding with AI. However when it came to designing the website I did a really bad job on this and as such had to spend a while having it fix different things. Part of this is I didn't have a plan going into it. If I would have taken some time to mock out or plan what I wanted I could have done better at creating it. I did find that having AI to make a plan first before Implementing the changes tended to get me better results however if I was better at prompting this would have likely been less nessary. 
### How to use the Google Cloud Platform (GCP)
  For a past project I had used GitHub actions and was very disappointed with the issues it had. as such I wanted to find a better way. I thought about local hosting the intake script but choose to use Google's Cloud Scheduler and Cloud Run. 
  Looking more into it I don't think I needed to use Cloud Scheduler. I could have just used Cloud Run as I later found A place I could add a schedule to it. I also used Big Query to hold the data and it all connected really nicely. I also got to use Google Maps but that is a different product from what I can tell.

## License

The code is licensed under the MIT License (see LICENSE).
The photos are © 2026 Benjamin Boone, all rights reserved, and are not covered by that license.
