# SnowMap Project
This project was created as a personal project and for my CS 452 class. However for that class we were just told to make something so this is primarily a personal project. I decided to do this after I learned about how data pipelines work and thought this would be a cool application of these skills. This also was a great opportunity to learn how to build with AI. I used Chat-GPT's codex for this project with a little help in initial planning from Claude.

View the website with the data [here](https://snowmap-web-981534773661.us-west3.run.app/)

## Purpose of the Project

The goal with this project is to make data about Utah's snow more accessible and to hopefully bring more attention and awareness to the drought conditions in Utah and throughout the Western United States. This has been a problem for about 25 years and only looks to be getting worse. Our reservoirs levels are dropping and the weather patterns are becoming more inconsistent. While just one person there are limits to what I can do to help conserve and manage water I can help spread awareness. 

The current tools out there for seeing snow levels that I was able to find were not quite what I wanted. I had found county-wide maps however while useful I felt these were too generalized. I know from personal experience that snow and weather conditions can vary from one side of Utah County to another. They also tend to be not responsive. I wanted responsiveness to be at the forefront of my project.

This tool provides a overlay map with up to 1 km resolution on the data. You can click on any cell to get the depth/SWE as well. SNOTEL stations are also displayed and can be selected for more precise measurements. You also can use the timeline feature to view how the snow across the state changes over a set period of time. 

## In action
![Demo Gif](./images/Snowgif.gif)

This is a short GIF of it in action. Due to GIF limits I was only able to show a short part of it.

## Features

- Interactive map of Utah snow depth and snow water equivalent (SWE).
- Daily modeled SNODAS estimates alongside SNOTEL station observations.
- Date picker and animated timeline for exploring available dates.
- Clickable map cells and stations with measurement details.
- Unit selection in inches or millimeters.
- Snow color style selection.
- Independent controls for the SNODAS and SNOTEL layers.
- Daily summary statistics for Utah.
- Shareable map views.



## What I learned

### Working with larger datasets
   
  This is the largest amount of data I have worked with. It came out to a couple of GB a year. I was hoping to have a larger historical backlog but due to the free tier constraints for BigQuery and wanting to save some of that for future incoming data I only backfilled a year. Also with this I worked to design a schema that would help reduce the amount of stored data. See more on that below.  
  
### The importance of having good AI prompts
  This is necessary whenever you are coding with AI. However when it came to designing the website I did a really bad job on this and as such had to spend a while having it fix different things. Part of this is I didn't have a plan going into it. If I would have taken some time to mock out or plan what I wanted I could have done better at creating it. I did find that having AI to make a plan first before implementing the changes tended to get me better results however if I was better at prompting this would have likely been less necessary. 
### How to use the Google Cloud Platform (GCP)
  For a past project I had used GitHub actions and was very disappointed with the issues it had. As such, I wanted to find a better way. I thought about local hosting the intake script but chose to use Google's Cloud Scheduler and Cloud Run. 
  Looking more into it I don't think I needed to use Cloud Scheduler. I could have just used Cloud Run as I later found a place I could add a schedule to it. I also used BigQuery to hold the data and it all connected really nicely. I also got to use Google Maps but that is a different product from what I can tell.
  
### Speeding up the overlay
One cool thing I did was change the overlay from individual cells to a raster overlay. Redrawing all the cells caused a bunch of lag so I had the idea to move to a single image that would go over it. This does mean we have some duplicate data but it speeds it up so much. 

## ERD

![ERD Diagram displaying the projects schema](images/erd.webp)

This is the diagram of my schema. To avoid duplicate date I save the Lat/Long for each cell and station separate from the daily values. With the one km resolution we have over 220,000 cells. We then have to store data for each day. This adds up fast. So the more data we could pull out of the daily table the better.

## AI use
   There are no AI features active in the use of the website. However AI was used to help build the project. This allowed me to build more/faster and do more for this project. One example is the intake/ conversion script. I would not have been able to do that without the help of AI.

## Fallbacks
In case of the intake script not finding data when it runs (Because it's not published) it will on future runs check the last 3 days and grab the data for them if we don't already have data for them. The date selector also only lets you select dates that we have data for.

## License

The code is licensed under the MIT License (see LICENSE).
The photos are © 2026 Benjamin Boone, all rights reserved, and are not covered by that license.
